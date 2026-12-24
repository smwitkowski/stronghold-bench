"""eval.fork: rewind a signed log to a slice, then continue with its own orders or with scripted ones."""
import json
import re
from pathlib import Path

import pytest

from bridge.errors import GameError
from bridge.game import EffectBuffer
from bridge.referee import Log, MatchReferee
from eval import fork as F
from eval.verify import read_log

KEY = "fork-key"
FULL, CAP = 60, 6


class Game:
    """Each landed attack takes 10 from the other lord. drift: the slice from which attacks take 5 instead."""
    def __init__(self, drift=None):
        self.tick, self.budget, self.events, self.drift = 0, CAP * 200, [], drift
        self.hp = {1: FULL, 2: FULL}
        self.effect_buffer = EffectBuffer()

    def state(self, *, player):
        return {"player": player, "tick": self.tick, "gold": 7, "population": 3, "buildings": [], "own_lord_id": player,
                "own_units": [{"id": player, "type": "lord", "hp": self.hp[player]},
                              {"id": 5, "type": "archer", "hp": 4}, {"id": 6, "type": "peasant", "hp": 9}]}

    def pins(self):
        return {"exe_sha256": "e", "ucp3_version": "3", "module_sha256": "m", "save_sha256": "v"}

    def match_result(self):
        dead = [p for p in (1, 2) if self.hp[p] <= 0]
        if not dead and self.tick < self.budget:
            return None
        winner = None if len(dead) == 2 or self.hp[1] == self.hp[2] else 1 if self.hp[1] > self.hp[2] else 2
        return {"winner": winner, "reason": "lord" if dead else "cap", "health": {str(p): max(0, self.hp[p]) for p in (1, 2)},
                "full_health": {"1": FULL, "2": FULL}}

    def flush_deferred_effects(self):
        self.effect_buffer.flush()

    def advance_observed(self, ticks, observe):
        self.tick += ticks
        observe()

    def hit(self, player):
        self.hp[3 - player] -= 5 if self.drift is not None and self.tick >= self.drift * 200 else 10

    def attack(self, unit_ids, target_id, *, player):
        if target_id == 0:
            raise GameError("no such target")
        self.effect_buffer.append(self.hit, player)
        return {"accepted": True}


class Client:
    def __init__(self, box, seat):
        self.box, self.seat = box, seat

    def _call(self, cmd, **args):
        self.box.calls.append((self.seat, cmd))
        if cmd == "look":
            if self.box.blind:
                raise GameError(self.box.blind)
            return {"units": []}
        return self.box.referee.call(self.seat, cmd, args)

    def attack(self):
        return self._call("attack", unit_ids=[1], target_id=9)

    def state(self):
        return self._call("state")

    def health(self):
        return {"ok": True, "flush_order": self.box.referee.flush_order, "admission": self.box.referee.admission}

    def close(self):
        pass


class Container:
    """BridgeContainer over the real referee and a fake game."""
    def __init__(self, directory, drift=None, blind=False, budget=CAP):
        self.directory, self.drift, self.calls, self.blind, self.budget = Path(directory), drift, [], blind, budget

    def __call__(self, scenario, seed, image=None, **rules):
        self.log_key = KEY
        self.referee = MatchReferee(Game(self.drift), {"scenario_name": scenario}, seed, KEY.encode(), self.directory, **rules)
        self.referee.game.budget = self.budget * 200  # after the start record, which pins the usual one
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.referee.log.close()

    def client(self, seat):
        return Client(self, seat)

    def logs(self, directory):
        source = self.referee.log.path
        (Path(directory) / source.name).write_bytes(source.read_bytes())


class Bot:
    """Attacks every slice when its seat is in `seats`."""
    def __init__(self, seat, seats):
        self.player, self.hits, self.seen = seat, seat in seats, 0

    def step(self, game):
        if self.hits:
            game.attack()

    def resolved(self, result):
        self.seen += 1


@pytest.fixture
def original(tmp_path):
    """Seat 1 hits in slices 0 and 1 and once is refused; seat 2 reads. Ends at the cap, 60-40 for seat 1."""
    box = Container(tmp_path / "original")("duel", 1, flush_order="alternate-by-slice", admission="by-slice")
    with box:
        one, two = box.client(1), box.client(2)
        for number in range(CAP):
            two._call("state")
            if number < 2:
                one.attack()
            if number == 2:
                with pytest.raises(GameError):
                    one._call("attack", unit_ids=[1], target_id=0)
            F.end_turns({1: one, 2: two}, {1: {}, 2: {}})
    log = read_log(box.referee.log.path)
    assert log[-1]["kind"] == "match_end" and log[-1]["outcome"]["winner"] == 1
    return log


def test_control_reaches_the_logged_ending_without_the_reads(tmp_path, original):
    box = Container(tmp_path / "fork")
    row = F.fork(original, 3, key=KEY.encode(), container_factory=box)
    assert row["difference"] is None and row["same_ending"] and row["control"] and row["authenticated"]
    assert row["margin"] == pytest.approx(1 - 40 / 60, abs=1e-6)
    assert (2, "state") not in box.calls


def test_policies_take_over_at_the_fork_and_both_seats_are_theirs(tmp_path, original):
    bots = []
    def make(seat):
        bots.append(Bot(seat, {2}))
        return bots[-1]
    row = F.fork(original, 2, make, key=KEY.encode(), container_factory=Container(tmp_path / "fork"))
    assert row["difference"] is None and not row["control"] and not row["same_ending"]
    assert row["margin"] == pytest.approx((60 - 40 - 40) / 60, abs=1e-6)  # seat 2's four hits after seat 1's two
    assert row["position"][2] == {"lord_hp": 40, "army": 1, "army_hp": 4, "gold": 7, "buildings": 0, "population": 3}
    assert [b.player for b in bots] == [1, 2] and all(b.seen == CAP - 2 for b in bots)


def test_a_drifted_prefix_is_reported_not_scored_as_exact(tmp_path, original):
    row = F.fork(original, 3, lambda seat: Bot(seat, ()), key=KEY.encode(), container_factory=Container(tmp_path / "a", drift=1))
    assert row["difference"] == "slice 1 fingerprint"
    control = F.fork(original, 3, key=KEY.encode(), container_factory=Container(tmp_path / "b", drift=1))
    assert control["difference"] == "slice 1 fingerprint" and not control["same_ending"]


def test_unkeyed_logs_are_marked_and_bad_requests_refused(tmp_path, original):
    assert F.fork(original, 1, container_factory=Container(tmp_path / "a"))["authenticated"] is False
    for at in (0, CAP):
        with pytest.raises(ValueError, match="at must be"):
            F.fork(original, at, key=KEY.encode(), container_factory=Container(tmp_path / "b"))
    with pytest.raises(ValueError):
        F.fork(original, 1, key=b"wrong", container_factory=Container(tmp_path / "c"))
    with pytest.raises(ValueError, match="match_end"):
        F.fork(original[:-1], 1, container_factory=Container(tmp_path / "d"))


def resigned(tmp_path, rows, change):
    """The rows after `change` edits each one, chained and signed again."""
    log = Log(tmp_path / "edited.jsonl", KEY.encode())
    for row in rows:
        row = {k: v for k, v in change(dict(row)).items() if k not in ("seq", "prev", "mac")}
        log.write(row.pop("kind"), **row)
    log.close()
    return read_log(log.path)


def test_a_control_with_another_ending_fails_even_when_every_slice_matches(tmp_path, original, monkeypatch, capsys):
    late = resigned(tmp_path, original, lambda e: {**e, "tick": e["tick"] + 1} if e["kind"] == "match_end" else e)
    row = F.fork(late, 3, key=KEY.encode(), container_factory=Container(tmp_path / "fork"))
    assert row["difference"] == "ending" and not row["same_ending"]
    for log, code in ((late, 1), (original, 0)):
        path = tmp_path / f"log{code}.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in log))
        real, box = F.fork, Container(tmp_path / f"cli{code}")
        with monkeypatch.context() as patch:
            patch.setattr(F, "fork", lambda *a, **k: real(*a, **k, container_factory=box))
            assert F.main([str(path), "--at", "3"]) == code
        assert json.loads(capsys.readouterr().out)["difference"] == ("ending" if code else None)


def test_a_match_that_ended_in_an_error_is_refused(tmp_path, original):
    def crash(e):
        if e["kind"] == "match_end":
            return {**e, "outcome": {"error": "game crashed"}}
        return {**e, "match_over": None} if e["kind"] == "slice" else e
    with pytest.raises(ValueError, match="only finished"):
        F.fork(resigned(tmp_path, original, crash), 3, lambda seat: Bot(seat, ()), key=KEY.encode(),
               container_factory=Container(tmp_path / "fork"))


def test_renumbered_slices_are_refused_without_a_key(tmp_path, original):
    odd = resigned(tmp_path, original, lambda e: {**e, "slice": e["slice"] + 1} if "slice" in e else e)
    with pytest.raises(ValueError, match="invalid slice 0"):
        F.fork(odd, 3, container_factory=Container(tmp_path / "fork"))


def test_a_look_that_fails_only_in_the_replay_is_fatal(tmp_path):
    box = Container(tmp_path / "original")("duel", 1, flush_order="alternate-by-slice", admission="by-slice")
    with box:
        seats = {1: box.client(1), 2: box.client(2)}
        for _ in range(CAP):
            box.referee.log.write("input", player=1, slice=box.referee.slice, cmd="look", args={"x": 1, "y": 1})
            F.end_turns(seats, {1: {}, 2: {}})
    log = read_log(box.referee.log.path)
    assert F.fork(log, 2, key=KEY.encode(), container_factory=Container(tmp_path / "a"))["difference"] is None
    # The match refused a look off the map too, without logging it; any other failure leaves the camera elsewhere.
    off_map = Container(tmp_path / "b", blind="(1,1) is off the map")
    assert F.fork(log, 2, key=KEY.encode(), container_factory=off_map)["difference"] is None
    for number, message in enumerate(("camera", "(2,1) is off the map")):
        with pytest.raises(GameError, match=re.escape(message)):
            F.fork(log, 2, key=KEY.encode(), container_factory=Container(tmp_path / f"c{number}", blind=message))


@pytest.mark.parametrize("policies", [None, lambda seat: Bot(seat, ())])
def test_a_replay_that_ends_early_reports_where_it_left_the_log(tmp_path, original, policies):
    row = F.fork(original, 4, policies, key=KEY.encode(), container_factory=Container(tmp_path / "a", budget=2))
    assert row["difference"] == "slice 1 match_over" and row["position"] is None and not row["same_ending"]


def test_end_turns_keep_the_logged_order_when_staggered():
    seen = []
    class Seat:
        def __init__(self, n): self.n = n
        def _call(self, cmd, **args): seen.append(self.n); return {}
    F.end_turns({1: Seat(1), 2: Seat(2)}, {2: {}, 1: {}}, stagger=0.02)
    assert seen == [2, 1]


class Field:
    """What PressBot sees: its army, and the enemy lord once the camera looks at the right dot."""
    def __init__(self, own, lord_at=(80, 80), dots=((40, 40, 2), (80, 80, 2))):
        self.own, self.lord_at, self.dots, self.orders = own, lord_at, dots, []

    def state(self):
        return {"own_units": self.own, "units": self.own, "minimap": [list(d) for d in self.dots], "gold": 0,
                "buildings": [{"type": "mercenary_post"}]}

    def look(self, x, y):
        lord = {"id": 99, "type": "lord", "owner": 2, "x": x, "y": y}
        return {"units": [lord] if (x, y) == self.lord_at else []}

    def attack(self, ids, target): self.orders.append(("attack", ids, target))
    def move(self, ids, x, y): self.orders.append(("move", ids, x, y))


def test_press_bot_splits_ranged_from_melee_and_leaves_workers_and_guards():
    own = [{"id": i, "type": t, "owner": 1} for i, t in enumerate(
        ["lord", "peasant", "arabian_swordsman", "spearman", "archer", "slinger", "engineer"], 1)]
    field = Field(own)
    F.PressBot(1).step(field)
    assert field.orders == [("attack", [5, 6], 99), ("attack", [3, 4], 99)]
    field = Field(own)
    F.PressBot(1, guard=2).step(field)
    assert field.orders == [("attack", [5, 6], 99)]


def test_press_bot_attacks_a_lord_already_in_view_when_no_enemy_is_outside_it():
    field = Field([{"id": 3, "type": "spearman", "owner": 1}], dots=())
    state = field.state()
    field.state = lambda: {**state, "enemy_units": [{"id": 99, "type": "lord", "owner": 2, "x": 1, "y": 1}]}
    F.PressBot(1).step(field)
    assert field.orders == [("attack", [3], 99)]


@pytest.mark.parametrize("wood, buildings, bought", [(0, ["market"], 10), (4, ["market"], 10), (5, ["market"], 5),
                                                      (9, ["market"], 5), (10, ["market"], 0), (0, [], 0),
                                                      (0, ["market", "mercenary_post"], 0)])
def test_press_bot_buys_the_wood_its_recruiting_post_needs(wood, buildings, bought):
    field = Field([])
    state = {**field.state(), "gold": 100, "stock": {"wood": wood}, "buildings": [{"type": b} for b in buildings]}
    field.state, field.find_sites = lambda: state, lambda *a, **k: []
    field.trade = lambda good, qty: field.orders.append((good, qty))
    F.PressBot(1).step(field)
    assert field.orders == ([("wood", bought)] if bought else [])


def test_press_bot_waits_out_its_delay_and_moves_when_no_lord_is_seen():
    field = Field([{"id": 3, "type": "spearman", "owner": 1}], lord_at=None)
    bot = F.PressBot(1, delay=2)
    bot.step(field); bot.step(field)
    assert field.orders == []
    bot.step(field)
    assert [o[0] for o in field.orders] == ["move"]


def test_margin_reads_either_end_record():
    summary = {"1": {"lord_hp": 50, "lord_max_hp": 100}, "2": {"lord_hp": 50, "lord_max_hp": 200}}
    assert F.margin({"summary": summary}) == 0.25
    assert F.margin({"outcome": {"health": {"1": 10, "2": 25}, "full_health": {"1": 100, "2": 50}}}) == -0.4
