"""eval.skills runner and verifier against a stub bridge: a real MatchReferee over a fake game, no Docker, no engine."""
import hashlib
import hmac
import json
import shutil
from pathlib import Path

import pytest

from bridge.referee import MatchReferee
from eval.skills import runner
from eval.skills.__main__ import main
from eval.skills.policies import POLICIES, SkillBot

SUMMARY = {"lord_hp": 150000, "lord_max_hp": 150000, "army_gold": 90, "siege_gold": 0, "kill_points": 0, "fort_gold": 175,
           "fort_damage_taken": 0, "enclosed": False, "was_enclosed": False, "gold": 2600, "stock_sell_gold": 436,
           "tax_net": 120, "food_delivered": 40, "population": 12, "popularity": 66.0}


class FakeGame:
    def __init__(self, budget):
        self.tick, self.budget, self.events, self.keeps = 0, budget, [], {1: (10, 10), 2: (90, 90)}
        self.taxes = []

    def state(self, *, player):
        return {"player": player, "tick": self.tick, "orders_remaining": 12, "buildings": []}

    def match_result(self):
        return {"reason": "tick cap", "winner": None} if self.tick >= self.budget else None

    def flush_deferred_effects(self):
        pass

    def advance_observed(self, ticks, observe):
        for _ in range(ticks):
            self.tick += 1
            if observe():
                break

    def set_tax(self, level, *, player):
        self.taxes.append((self.tick, player, level))
        return {"tax": level}


class SummaryReferee(MatchReferee):
    """The real referee, with the engine-only summary replaced by a fixed one."""
    def _initialize(self):
        super()._initialize()
        self._forts = {}

    def _update_forts(self, removed=None):
        pass

    def _match_summary(self):
        return {"1": dict(SUMMARY), "2": dict(SUMMARY, tax_net=0)}


class StubClient:
    def __init__(self, ref, seat):
        self.ref, self.seat = ref, seat

    def __getattr__(self, cmd):
        return lambda **args: self.ref.call(self.seat, cmd, args)

    def set_tax(self, level):
        return self.ref.call(self.seat, "set_tax", {"level": level})

    def close(self):
        pass


class StubContainer:
    """BridgeContainer's interface: the scenario file is read from scenario_dir as bridge/server.py reads it."""
    made = []

    def __init__(self, scenario, seed, image=None, scenario_dir=None):
        raw = (Path(scenario_dir) / f"{scenario}.json").read_bytes()
        config = dict(json.loads(raw), scenario_name=scenario, scenario_sha256=hashlib.sha256(raw).hexdigest())
        self.log_key = "k" * 64
        self.dir = Path(scenario_dir).parent / f"stub-{len(self.made)}"
        self.ref = SummaryReferee(FakeGame(config["tick_budget"]), config, seed, self.log_key.encode(), self.dir)
        self.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.ref.log.close()

    def client(self, seat=1):
        return StubClient(self.ref, seat)

    def logs(self, destination):
        shutil.copy(self.ref.log.path, destination)


class TaxEveryTurn(SkillBot):
    def play(self, game, state):
        self.order(game, "set_tax", 1)


@pytest.fixture
def spec(monkeypatch, tmp_path):
    monkeypatch.setitem(POLICIES, "taxer", TaxEveryTurn)
    monkeypatch.setattr(runner.tempfile, "tempdir", str(tmp_path))
    return {"id": "lt-9", "category": "long-term", "brief": "Tax, then hands off.", "scenario": {"base": "pvp-ltn-fast", "peace_ticks": 0},
            "seed": 3, "handoff_tick": 600, "end_tick": 1400, "stressor": "none",
            "policies": {"positive": "taxer", "negative": "nop"},
            "objective": {"metric": "agent.tax_net", "pass": {"op": ">=", "value": 100}, "score": {"zero": 0, "full": 200},
                          "require": [{"metric": "agent.popularity", "op": ">=", "value": 50}]},
            "variants": {"public": [{"id": "p2", "seed": 4, "start_gold": 500}], "heldout_commitment": "0" * 64}}


def rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines()]


def test_agent_gives_no_orders_after_handoff_and_the_run_verifies(spec, tmp_path):
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:positive", out, container_factory=StubContainer)
    assert row["status"] == "finished" and row["failure_class"] == "none"
    assert (row["value"], row["passed"], row["score"]) == (120, True, 0.6)
    assert row["scored_tick"] == 1400 and row["agent_slices"] == 3  # slices opening at 0, 200, 400 (< 600)
    game = StubContainer.made[-1].ref.game
    assert [t for t, p, _ in game.taxes if p == 1] == [0, 200, 400]
    keys = out / "keys"
    assert oct(keys.stat().st_mode & 0o777) == "0o700" and oct((keys / f"{row['run']}.key").stat().st_mode & 0o777) == "0o600"
    assert not (out / f"{row['run']}.key").exists()
    entries = rows(out / f"{row['run']}.jsonl")
    assert runner.handoff_check(entries, 600) == (3, [])
    assert entries[0]["scenario_name"] == "skills-lt-9-public" and entries[0]["tick_budget"] == 1400
    assert runner.verify_dir(out, {"lt-9": spec}) == [(row, [])]
    assert main(["verify", str(out)]) == 1  # the CLI loads the repository's challenges, which have no lt-9


def test_variant_overrides_reach_the_signed_start_record(spec, tmp_path):
    row = runner.run(spec, "p2", "scripted:negative", tmp_path / "runs", container_factory=StubContainer)
    start = rows(tmp_path / "runs" / f"{row['run']}.jsonl")[0]
    assert (start["seed"], start["scenario"]["start_gold"], start["scenario"]["peace_ticks"]) == (4, 500, 0)
    assert runner.verify_dir(tmp_path / "runs", {"lt-9": spec}) == [(row, [])]


def resign(entries, key):
    prev = ""
    for seq, entry in enumerate(entries):
        entry.pop("mac", None)
        entry.update(seq=seq, prev=prev)
        entry["mac"] = prev = hmac.new(key, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    return entries


def test_verify_fails_a_log_with_an_agent_order_after_handoff(spec, tmp_path):
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:positive", out, container_factory=StubContainer)
    path = out / f"{row['run']}.jsonl"
    entries = rows(path)
    at = next(i for i, e in enumerate(entries) if e["kind"] == "end_turn" and e["player"] == 1 and e["slice"] == 4)
    forged = [{"kind": "input", "player": 1, "slice": 4, "cmd": "set_tax", "args": {"level": 8}},
              {"kind": "submission", "player": 1, "slice": 4, "cmd": "set_tax", "input_seq": 0, "queue_order": 0,
               "stage": "submit", "ok": True, "error": None}]
    entries[at:at] = forged
    data = "".join(json.dumps(e, sort_keys=True) + "\n" for e in resign(entries, b"k" * 64))
    path.write_text(data)
    tampered = dict(row, episode_sha256=hashlib.sha256(data.encode()).hexdigest())
    problems = runner.verify_run(spec, tampered, out)
    assert problems[0].startswith("agent-seat orders or reads after the handoff slice 3")
    assert "status recomputed as 'error', row has 'finished'" in problems and "passed recomputed as False, row has True" in problems

    entries[at + 1]["ok"] = False  # an edit without the key breaks the MAC chain
    path.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in entries))
    problems = runner.verify_run(spec, row, out)
    assert "episode SHA-256 differs from the result row" in problems
    assert any(p.startswith("log: invalid MAC") for p in problems)


def test_verify_recomputes_the_objective_and_checks_the_scenario(spec, tmp_path):
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:positive", out, container_factory=StubContainer)
    assert runner.verify_run(spec, dict(row, value=999, passed=False), out) == [
        "value recomputed as 120, row has 999", "passed recomputed as True, row has False"]
    harder = json.loads(json.dumps(spec))
    harder["end_tick"] = 2000
    assert any(p.startswith("start tick_budget") for p in runner.verify_run(harder, row, out))
    other = dict(spec, scenario={"base": "pvp-ltn-fast", "peace_ticks": 200})
    assert any(p.startswith("start scenario_sha256") for p in runner.verify_run(other, row, out))
    (out / "keys" / f"{row['run']}.key").unlink()
    assert runner.verify_run(spec, row, out)[-1].startswith("UNAUTHENTICATED")


def test_llm_policy_refuses_without_budget_and_prices(spec, tmp_path):
    def never(**kwargs):
        raise AssertionError("no container may start")
    for kwargs in ({}, {"budget": 5}, {"prices": {"m": [1, 2]}}):
        with pytest.raises(runner.RunError, match="--budget and --prices"):
            runner.run(spec, "public", "llm:m", tmp_path / "runs", container_factory=never, **kwargs)
    assert not (tmp_path / "runs").exists()
    with pytest.raises(SystemExit) as exc:
        main(["run", "--challenge", "econ-1", "--policy", "llm:some-model", "--output", str(tmp_path / "cli")])
    assert exc.value.code == 2 and not (tmp_path / "cli").exists()


def test_policy_names_and_repeat_runs(spec, tmp_path):
    with pytest.raises(runner.RunError):
        runner.resolve_policy(spec, "scripted:nonesuch")
    with pytest.raises(runner.RunError):
        runner.resolve_policy(spec, "human:me")
    assert runner.resolve_policy(spec, "scripted:negative") == ("scripted", "nop")
    runner.run(spec, "public", "scripted:negative", tmp_path / "runs", container_factory=StubContainer)
    with pytest.raises(runner.RunError, match="already has output"):
        runner.run(spec, "public", "scripted:negative", tmp_path / "runs", container_factory=StubContainer)
    (tmp_path / "runs" / "lt-9.public.scripted-negative.jsonl").unlink()  # the key alone still blocks a re-run
    with pytest.raises(runner.RunError, match="already has output"):
        runner.run(spec, "public", "scripted:negative", tmp_path / "runs", container_factory=StubContainer)


def test_the_key_never_reaches_a_result_row_even_when_play_fails_with_it(spec, tmp_path):
    class Leaky(StubContainer):
        def client(self, seat=1):
            raise RuntimeError(f"bridge said {self.log_key}")
    row = runner.run(spec, "public", "scripted:positive", tmp_path / "runs", container_factory=Leaky)
    assert row["error"] == "RuntimeError" and row["status"] == "error"
    assert "k" * 64 not in (tmp_path / "runs" / "results.jsonl").read_text()
    assert (tmp_path / "runs" / "keys" / f"{row['run']}.key").read_text() == "k" * 64  # saved before play


def test_brief_prompt_keeps_the_default_prompt_as_its_prefix(spec):
    from env.opponents import default_system_prompt
    prompt = runner.brief_prompt(spec)
    assert prompt.startswith(default_system_prompt(1) + "\n\nSkills challenge lt-9: Tax, then hands off.")
    assert "After tick 600" in prompt


def test_a_container_that_will_not_start_leaves_a_technical_row(spec, tmp_path):
    class Broken(StubContainer):
        def __enter__(self):
            raise OSError("docker refused")
    row = runner.run(spec, "public", "scripted:positive", tmp_path / "runs", container_factory=Broken)
    assert (row["status"], row["failure_class"], row["error"], row["passed"]) == ("error", "technical", "OSError", False)
    assert rows(tmp_path / "runs" / "results.jsonl") == [row]
    assert runner.verify_run(spec, dict(row, run="../x"), tmp_path / "runs") == ["malformed run name"]


def test_waller_rings_round_blocked_tiles_and_fills_gaps():
    from collections import deque
    from eval.skills.policies import WallerBot

    class Map:  # keep middle (100, 100); a 2x2 building and a tree sit on the radius-6 square
        def __init__(self):
            self.blocked = {(106, 100), (99, 94), (100, 94), (99, 93), (100, 93)}
            self.walls, self.unit, self.orders = set(), (94, 103), []

        def state(self):
            if self.unit == "leaving":
                self.unit = None
            units = [{"id": 7, "owner": 1, "type": "spearman", "x": self.unit[0], "y": self.unit[1]}] if self.unit else []
            return {"orders_remaining": 12, "buildings": [{"type": "keep", "x": 97, "y": 97}], "units": units}

        def move(self, ids, x, y):
            assert ids == [7] and max(abs(x - 100), abs(y - 100)) <= 3  # well inside the ring
            self.orders.append(("move", x, y))
            self.unit = "leaving"  # off the tile by the next turn

        def map(self, x0, y0, x1, y1):
            ch = lambda x, y: "#" if (x, y) in self.walls else "T" if (x, y) in self.blocked else "."
            return "\n".join("".join(ch(x, y) for x in range(x0, x1 + 1)) for y in range(y0, y1 + 1))

        def build_wall(self, x1, y1, x2, y2, kind, partial):
            assert (x1 == x2 or y1 == y2) and kind == "wall" and partial is True
            self.orders.append((x1, y1, x2, y2))
            for k in range(max(abs(x2 - x1), abs(y2 - y1)) + 1):
                p = (x1 + k * (x2 > x1), y1 + k * (y2 > y1))
                assert p not in self.blocked
                if p != (self.unit if self.unit != "leaving" else (94, 103)):
                    self.walls.add(p)

    def enclosed(walls):
        seen, queue = {(100, 100)}, deque([(100, 100)])
        while queue:
            x, y = queue.popleft()
            for p in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if max(abs(p[0] - 100), abs(p[1] - 100)) > 20:
                    return False
                if p not in seen and p not in walls:
                    seen.add(p)
                    queue.append(p)
        return True

    game, bot = Map(), WallerBot()
    bot.step(game)  # a spearman stands on one ring tile: it is sent inside, and that tile is skipped this turn
    assert game.orders[0][0] == "move" and len(game.orders) <= 12 and not enclosed(game.walls)
    game.orders = []
    bot.step(game)
    assert (94, 103, 94, 103) in game.orders and enclosed(game.walls)
    game.orders = []
    bot.step(game)
    assert game.orders == []


def test_garrison_sets_each_soldier_aggressive_once():
    from eval.skills.policies import GarrisonBot

    class Game:
        def __init__(self):
            self.calls, self.units = [], [{"id": 1, "owner": 1, "type": "arabian_archer", "x": 100, "y": 100}]

        def state(self):
            return {"orders_remaining": 12, "gold": 0, "idle_peasants": 0, "units": self.units,
                    "buildings": [{"type": "keep", "x": 97, "y": 97}, {"type": "mercenary_post"}]}

        def set_stance(self, ids, stance):
            self.calls.append((list(ids), stance))
            return {"set": stance}

    game, bot = Game(), GarrisonBot()
    bot.step(game)
    game.units = game.units + [{"id": 2, "owner": 1, "type": "arabian_swordsman", "x": 101, "y": 100},
                               {"id": 3, "owner": 1, "type": "spearman", "x": 101, "y": 101}]
    bot.step(game)
    bot.step(game)
    assert game.calls == [([1], "aggressive"), ([2], "aggressive")]


# ---- Astra's PR #49 reproductions -------------------------------------------------------------------------------------

def dig(proxy):
    """The raw client, pulled out of the turn proxy's closure: in-process code can always do this."""
    cells = type(proxy).__getattr__.__closure__
    return next(c.cell_contents for c in cells if hasattr(c.cell_contents, "end_turn"))


class KeepsClient(TaxEveryTurn):
    """Keeps the seat's client from its step and acts from resolved() once the handoff slice (3) has opened."""
    raw = False

    def step(self, game):
        self.saved = dig(game) if self.raw else game
        super().step(game)

    def resolved(self, result):
        super().resolved(result)
        if self.turn == 3:
            self.saved.state()
            self.saved.set_tax(2)


class BypassesProxy(KeepsClient):
    raw = True


def test_a_policy_that_keeps_its_client_is_refused_after_its_turn(spec, tmp_path, monkeypatch):
    monkeypatch.setitem(POLICIES, "keeper", KeepsClient)
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:keeper", out, container_factory=StubContainer)
    assert (row["status"], row["error"], row["passed"], row["score"]) == ("error", "RunError", False, 0.0)
    entries = rows(out / f"{row['run']}.jsonl")
    assert runner.handoff_check(entries, 600)[1] == []  # the late read and order never reached the referee
    assert runner.verify_dir(out, {"lt-9": spec}) == [(row, [])]


def test_post_handoff_rows_fail_the_run_and_verify_also_from_a_truncated_prefix(spec, tmp_path, monkeypatch):
    monkeypatch.setitem(POLICIES, "bypass", BypassesProxy)
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:bypass", out, container_factory=StubContainer)
    assert (row["status"], row["failure_class"], row["passed"], row["score"]) == ("error", "integrity", False, 0.0)
    assert row["problems"][0].startswith("agent-seat orders or reads after the handoff slice 3")
    assert runner.verify_dir(out, {"lt-9": spec})[0][1][0].startswith("agent-seat orders or reads after the handoff")
    path = out / f"{row['run']}.jsonl"
    entries = rows(path)
    late = next(i for i, e in enumerate(entries) if e.get("kind") == "submission" and e.get("player") == 1
                and e.get("slice") == 3)
    data = "".join(path.read_text().splitlines(keepends=True)[:late + 1])  # the signed prefix, no slice 3 close
    path.write_text(data)
    cut = dict(row, episode_sha256=hashlib.sha256(data.encode()).hexdigest(), status="unfinished", failure_class="budget",
               passed=False, score=0.0, value=None, gates=[], scored_tick=None, outcome=None, problems=[])
    problems = runner.verify_run(spec, cut, out)
    assert problems[0].startswith("agent-seat orders or reads after the handoff slice 3")
    assert not any("chain" in p or "MAC" in p for p in problems), problems  # the prefix still authenticates


def test_verify_derives_the_result_from_the_log_whatever_the_row_says(spec, tmp_path):
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:positive", out, container_factory=StubContainer)
    flipped = dict(row, status="unfinished", failure_class="budget", passed=False, value=987, score=0.99)
    problems = runner.verify_run(spec, flipped, out)
    assert "status recomputed as 'finished', row has 'unfinished'" in problems and "value recomputed as 120, row has 987" in problems
    assert runner.verify_run(spec, dict(row, status="unfinished", failure_class="budget", passed=False, score=0.0), out)
    for field, value in (("scenario_sha256", "0" * 64), ("seed", 99), ("gates", []), ("scored_tick", 1200),
                         ("outcome", {"winner": 1}), ("log_valid", False), ("stressor", "cpu")):
        assert runner.verify_run(spec, dict(row, **{field: value}), out), field


def test_a_cleanup_failure_is_recorded_without_changing_the_signed_result(spec, tmp_path):
    class Teardown(StubContainer):
        def __exit__(self, *exc):
            super().__exit__(*exc)
            raise RuntimeError("docker rm failed")
    out = tmp_path / "runs"
    row = runner.run(spec, "public", "scripted:positive", out, container_factory=Teardown)
    assert (row["status"], row["passed"], row["score"], row["cleanup_error"], row["error"]) == ("finished", True, 0.6, "RuntimeError", None)
    assert runner.verify_dir(out, {"lt-9": spec}) == [(row, [])]
    assert runner.verify_run(spec, dict(row, status="error", failure_class="technical", passed=False, score=0.0), out)


def heldout_bytes(salt="a1", indent=None):
    doc = {"format": 1, "salt": salt, "challenges": {"lt-9": [{"id": "testonly", "seed": 77}]}}
    return json.dumps(doc, indent=indent).encode()


def test_held_out_bytes_must_match_the_commitment_on_run_and_verify(spec, tmp_path):
    data = heldout_bytes()
    spec = dict(spec, variants=dict(spec["variants"], heldout_commitment=hashlib.sha256(data).hexdigest()))
    out = tmp_path / "runs"
    for other in (heldout_bytes(salt="a2"), heldout_bytes(indent=1), data + b" "):
        with pytest.raises(runner.RunError, match="commitment"):
            runner.run(spec, "testonly", "scripted:positive", out, heldout=other, container_factory=StubContainer)
    with pytest.raises(runner.RunError, match="raw bytes"):
        runner.run(spec, "testonly", "scripted:positive", out, heldout=json.loads(data), container_factory=StubContainer)
    row = runner.run(spec, "testonly", "scripted:positive", out, heldout=data, container_factory=StubContainer)
    assert row["heldout"] == spec["variants"]["heldout_commitment"] and row["seed"] == 77
    assert runner.verify_run(spec, row, out, data) == []
    assert runner.verify_run(spec, row, out) == ["held-out row: the held-out file is needed to verify it"]
    for other in (heldout_bytes(salt="a2"), heldout_bytes(indent=1)):
        assert runner.verify_run(spec, row, out, other) == ["held-out file does not match the challenge's commitment"]
    assert "held-out row does not carry the spec's commitment" in runner.verify_run(spec, dict(row, heldout=None), out, data)
    path = tmp_path / "other.json"
    path.write_bytes(heldout_bytes(salt="a2"))
    with pytest.raises(SystemExit) as exc:
        main(["verify", str(out), "--heldout", str(path)])
    assert exc.value.code == 2


def test_a_malformed_private_variant_is_a_clean_cli_error(tmp_path, monkeypatch, capsys):
    from eval.skills import __main__ as cli
    private = json.dumps({"challenges": {"econ-1": [{"id": "t1", "seed": 7, "stressor": "bot:nop"}]}}).encode()
    specs = cli.load()
    specs["econ-1"]["variants"] = dict(specs["econ-1"]["variants"], heldout_commitment=hashlib.sha256(private).hexdigest())
    monkeypatch.setattr(cli, "load", lambda: specs)
    path = tmp_path / "private.json"
    path.write_bytes(private)
    with pytest.raises(SystemExit) as exc:
        main(["run", "--challenge", "econ-1", "--variant", "t1", "--policy", "scripted:positive", "--heldout", str(path),
              "--output", str(tmp_path / "runs")])
    assert exc.value.code == 2 and "bot:nop never sends an order" in capsys.readouterr().err


def test_two_launches_cannot_claim_one_run_name(spec, tmp_path):
    import threading
    entered, release = threading.Event(), threading.Event()

    class Slow(StubContainer):
        def __init__(self, *args, **kwargs):
            entered.set()
            release.wait(10)
            super().__init__(*args, **kwargs)
    out = tmp_path / "runs"
    first = {}
    thread = threading.Thread(target=lambda: first.update(row=runner.run(spec, "public", "scripted:positive", out,
                                                                         container_factory=Slow)))
    thread.start()
    assert entered.wait(10)
    with pytest.raises(runner.RunError, match="reserved by another launch"):
        runner.run(spec, "public", "scripted:positive", out, container_factory=StubContainer)
    release.set()
    thread.join(10)
    assert first["row"]["status"] == "finished" and not list(out.glob(".*.lock"))
    assert runner.verify_dir(out, {"lt-9": spec}) == [(first["row"], [])]
    assert not list((out / "keys").glob("*attempt*")) and not list(out.glob("*attempt*"))


# ---- Astra's PR #49 round two: turns advanced by the policy ---------------------------------------------------------

from crusader import Game  # noqa: E402

from eval.skills import load  # noqa: E402


class LocalGame(Game):
    """The real SDK client, with only its HTTP transport replaced by the fixture referee."""
    def __init__(self, ref, seat):
        super().__init__("http://mock")
        self.ref, self.seat = ref, seat

    def _request(self, method, path, args=None, token=None):
        assert path.startswith("/api/")
        return self.ref.call(self.seat, path[5:], args or {})


class LocalContainer(StubContainer):
    def client(self, seat=1):
        return LocalGame(self.ref, seat)


class Advance:
    """Advances the game itself at its 12th step (slice 11, before lt-3's handoff at 2400): through the policy client
    (`via` proxy), or through the raw client dug out of it (`via` raw), with these max_ticks hints."""
    via, hints = "proxy", (200, 1)

    def __init__(self, player):
        self.turn = 0

    def step(self, game):
        self.turn += 1
        if self.turn == 12:
            target = dig(game) if self.via == "raw" else game
            for n in self.hints:
                target._call(cmd="end_turn", max_ticks=n)

    def resolved(self, result):
        pass


class AdvanceFromResolved(TaxEveryTurn):
    """Astra's second path: keep the step client, and after the runner's end_turn for slice 11 end the frozen slice 12
    with a one-tick hint through the client underneath."""
    def step(self, game):
        self.saved = game
        super().step(game)

    def resolved(self, result):
        super().resolved(result)
        if result.get("slice") == 11:
            dig(self.saved).end_turn(max_ticks=1)


@pytest.fixture
def lt3(monkeypatch, tmp_path):
    monkeypatch.setattr(runner.tempfile, "tempdir", str(tmp_path))
    return load()["lt-3"]


def test_the_policy_client_offers_reads_and_orders_only(lt3, tmp_path):
    container = LocalContainer(scenario="x", seed=1, scenario_dir=_scenario(lt3, tmp_path))
    proxy, close = runner.turn_client(container.client(1))
    assert proxy.state()["tick"] == 0 and proxy._call("state")["tick"] == 0 and proxy._call(cmd="state")["tick"] == 0
    for attempt in (lambda: proxy.end_turn(), lambda: proxy._call("end_turn"), lambda: proxy._call(cmd="end_turn"),
                    lambda: proxy._call(cmd="end_turn", max_ticks=1), lambda: proxy._call("end_turn ", max_ticks=200),
                    lambda: proxy._call("state", "end_turn"), lambda: proxy._client, lambda: proxy._request,
                    lambda: proxy.reset, lambda: proxy.close, lambda: proxy.ref, lambda: proxy.token):
        with pytest.raises(runner.RunError):
            attempt()
    assert not hasattr(proxy, "__dict__")
    close()
    with pytest.raises(runner.RunError, match="turn is over"):
        proxy.state()
    container.ref.log.close()
    assert not any(e.get("kind") == "end_turn" for e in rows(container.ref.log.path))


def _scenario(spec, tmp_path):
    d = tmp_path / "scen"
    d.mkdir(exist_ok=True)
    (d / "x.json").write_bytes(runner.scenario_bytes(spec, {"id": "public", "seed": spec["seed"]}))
    return d


def test_lt3_control_passes_and_verifies(lt3, tmp_path, monkeypatch):
    monkeypatch.setitem(POLICIES, "taxer", TaxEveryTurn)  # the fake game has no find_sites for lt-3's own policies
    out = tmp_path / "runs"
    row = runner.run(lt3, "public", "scripted:taxer", out, container_factory=LocalContainer)
    assert (row["status"], row["passed"], row["agent_end_turns"]) == ("finished", True, 30)
    assert runner.verify_dir(out, {"lt-3": lt3}) == [(row, [])] and main(["verify", str(out)]) == 0
    assert runner.verify_run(lt3, dict(row, agent_end_turns=29), out) and runner.verify_run(lt3, dict(row, agent_end_turns="30"), out)


@pytest.mark.parametrize("hints", [(200, 1), (200,) * 19], ids=["one-tick", "all-frozen"])
def test_a_policy_cannot_end_turns_through_its_client(lt3, tmp_path, monkeypatch, hints):
    monkeypatch.setitem(POLICIES, "advance", type("A", (Advance,), {"hints": hints}))
    out = tmp_path / "runs"
    row = runner.run(lt3, "public", "scripted:advance", out, container_factory=LocalContainer)
    assert (row["status"], row["error"], row["passed"], row["score"]) == ("error", "RunError", False, 0.0)
    entries = rows(out / f"{row['run']}.jsonl")
    assert sum(e.get("kind") == "end_turn" and e.get("player") == 1 for e in entries) == row["agent_end_turns"] == 11
    assert runner.verify_dir(out, {"lt-3": lt3}) == [(row, [])]  # an honest error row
    forged = dict(row, status="finished", failure_class="none", passed=True, score=0.4, value=120)
    assert runner.verify_run(lt3, forged, out)


def _fails_everywhere(lt3, out, row):
    assert (row["status"], row["failure_class"], row["passed"], row["score"]) == ("error", "integrity", False, 0.0)
    problems = runner.verify_run(lt3, row, out)
    assert any("advanced outside the runner" in p for p in problems), problems
    assert main(["verify", str(out)]) == 1
    forged = dict(row, status="finished", failure_class="none", passed=True, score=0.4, value=120, problems=[])
    assert runner.verify_run(lt3, forged, out)
    return problems


@pytest.mark.parametrize("hints", [(200, 1), (200,) * 19, (200,)], ids=["one-tick", "all-frozen", "default-length"])
def test_turns_advanced_past_the_client_fail_run_and_verify(lt3, tmp_path, monkeypatch, hints):
    monkeypatch.setitem(POLICIES, "advance", type("A", (Advance,), {"via": "raw", "hints": hints}))
    out = tmp_path / "runs"
    row = runner.run(lt3, "public", "scripted:advance", out, container_factory=LocalContainer)
    problems = _fails_everywhere(lt3, out, row)
    entries = rows(out / f"{row['run']}.jsonl")
    signed = sum(e.get("kind") == "end_turn" and e.get("player") == 1 for e in entries)
    assert signed == row["agent_end_turns"] + len(hints)
    assert any("max_ticks 1," in p for p in problems) == (1 in hints)


def test_a_retained_client_cannot_end_a_frozen_turn(lt3, tmp_path, monkeypatch):
    monkeypatch.setitem(POLICIES, "late", AdvanceFromResolved)
    out = tmp_path / "runs"
    row = runner.run(lt3, "public", "scripted:late", out, container_factory=StubContainer)
    problems = _fails_everywhere(lt3, out, row)
    assert any("max_ticks 1," in p for p in problems) and any("off the schedule" in p for p in problems)


def _drop_count(out):
    """Rewrite results.jsonl with agent_end_turns deleted from every row, as in a row written before it was recorded."""
    path = out / "results.jsonl"
    stripped = [{k: v for k, v in r.items() if k != "agent_end_turns"} for r in rows(path)]
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in stripped))
    return stripped


def test_a_row_without_the_end_turn_count_fails_unless_legacy_is_allowed(lt3, tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(POLICIES, "taxer", TaxEveryTurn)
    out = tmp_path / "runs"
    runner.run(lt3, "public", "scripted:taxer", out, container_factory=LocalContainer)
    row, = _drop_count(out)
    problems = runner.verify_run(lt3, row, out)
    assert problems == [p for p in problems if "agent_end_turns" in p] and problems[0].startswith("integrity:")
    capsys.readouterr()
    assert main(["verify", str(out)]) == 1 and "FAIL" in capsys.readouterr().out
    assert runner.verify_run(lt3, row, out, allow_legacy_count=True) == []
    assert main(["verify", str(out), "--allow-legacy-count"]) == 0
    assert "OK   lt-3.public.scripted-taxer finished pass=True value=120 (legacy: end_turn count not recorded, check skipped)" \
        in capsys.readouterr().out


def test_an_extra_full_length_advance_with_the_count_deleted_fails_without_the_flag(lt3, tmp_path, monkeypatch):
    monkeypatch.setitem(POLICIES, "advance", type("A", (Advance,), {"via": "raw", "hints": (200,)}))
    out = tmp_path / "runs"
    runner.run(lt3, "public", "scripted:advance", out, container_factory=LocalContainer)
    row, = _drop_count(out)
    forged = dict(row, status="finished", failure_class="none", passed=True, score=0.4, value=120, problems=[])
    (out / "results.jsonl").write_text(json.dumps(forged, sort_keys=True) + "\n")
    assert any("agent_end_turns" in p for p in runner.verify_run(lt3, forged, out))
    assert main(["verify", str(out)]) == 1


# ---- Astra's PR #49 round four: a slice that closes early needs a signed alert ------------------------------------------

def stop_early(monkeypatch, at, run, alerts=()):
    """The fake engine stops the slice opening at `at` after `run` ticks, signing these (player, tick) match alerts."""
    original = FakeGame.advance_observed

    def advance(self, ticks, observe):
        if self.tick != at:
            return original(self, ticks, observe)
        self.events += [{"type": "match_alert", "tick": t, "player": p, "text": "test alert"} for p, t in alerts]
        return original(self, run, observe)
    monkeypatch.setattr(FakeGame, "advance_observed", advance)


def _early_close_row(spec, tmp_path, monkeypatch, container=LocalContainer):
    monkeypatch.setitem(POLICIES, "taxer", TaxEveryTurn)
    out = tmp_path / "runs"
    return out, runner.run(spec, "public", "scripted:taxer", out, container_factory=container)


@pytest.mark.parametrize("run", [99, 100, 150])
def test_a_frozen_slice_closed_early_without_an_alert_fails(lt3, tmp_path, monkeypatch, run):
    stop_early(monkeypatch, 2400, run)
    out, row = _early_close_row(lt3, tmp_path, monkeypatch)
    assert (row["status"], row["failure_class"], row["passed"], row["score"]) == ("error", "integrity", False, 0.0)
    problems = runner.verify_run(lt3, row, out)
    assert any(f"slice 12 opened at 2400 must close at 2600 (no signed alert" in p for p in problems), problems
    assert main(["verify", str(out)]) == 1
    assert runner.verify_run(lt3, dict(row, status="finished", failure_class="none", passed=True, score=0.4, problems=[]), out)
    assert any("must close at 2600" in p for p in runner.verify_run(lt3, row, out, allow_legacy_count=True))


@pytest.mark.parametrize("alerts,run,ok", [
    ([(1, 2550)], 150, True),               # the alert stops the slice where it fires
    ([(1, 2420)], 100, True),               # an alert before alert_min_ticks stops it at the minimum
    ([(1, 2420)], 150, False),              # stale: the referee would have stopped at 2500
    ([(1, 2550)], 100, False),              # closed before the alert
    ([(1, 2490)], 99, False),               # never before alert_min_ticks
    ([(2, 2550)], 150, False),              # seat 2 is lt-3's CPU: its alerts never stop a slice
    ([(2, 2550), (1, 2550)], 150, True),
], ids=["at-alert", "at-minimum", "stale", "before-alert", "under-minimum", "cpu-alert-only", "both-seats"])
def test_an_early_close_needs_the_alert_that_stops_it(lt3, tmp_path, monkeypatch, alerts, run, ok):
    stop_early(monkeypatch, 2400, run, alerts)
    out, row = _early_close_row(lt3, tmp_path, monkeypatch)
    assert (row["status"], row["passed"]) == (("finished", True) if ok else ("error", False))
    assert (runner.verify_run(lt3, row, out) == []) == ok and (main(["verify", str(out)]) == 0) == ok


@pytest.mark.parametrize("alerts,ok", [([(2, 950)], True), ([], False)], ids=["seat-2-alert", "no-alert"])
def test_seat_2s_alert_stops_the_shared_slice_when_seat_2_is_not_the_cpu(spec, tmp_path, monkeypatch, alerts, ok):
    """With seat 2 a player (stressor none, no AI seat), the referee stops the shared slice on either seat's alert. On
    pvp-inches-apart alert_min_ticks is 100 (on pvp-ltn-fast it is 200, so an alert never shortens a slice there)."""
    spec = dict(spec, scenario={"base": "pvp-inches-apart", "peace_ticks": 0})
    stop_early(monkeypatch, 800, 150, alerts)
    out, row = _early_close_row(spec, tmp_path, monkeypatch, container=StubContainer)
    assert (row["status"], row["passed"]) == (("finished", True) if ok else ("error", False))
    assert (runner.verify_run(spec, row, out) == []) == ok


# ---- Astra's PR #49 round five: alerts belong to their slice, and a match-ending slice is the last ---------------------

@pytest.mark.parametrize("at,ok", [(2399, False), (2400, False), (2401, True)])
@pytest.mark.parametrize("legacy", [False, True], ids=["count", "legacy"])
def test_an_alert_counts_only_inside_its_slice(lt3, tmp_path, monkeypatch, at, ok, legacy):
    """The engine advances a tick before it observes, so slice 12 (opened at 2400) can't carry an alert stamped 2400."""
    stop_early(monkeypatch, 2400, 100, [(1, at)])
    out, row = _early_close_row(lt3, tmp_path, monkeypatch)
    assert (row["status"], row["passed"]) == (("finished", True) if ok else ("error", False))
    if legacy:
        row, = _drop_count(out)
    problems = runner.verify_run(lt3, row, out, allow_legacy_count=legacy)
    assert (problems == []) == ok
    if not ok:
        assert any("stamped outside slice 12 (ticks 2400-2500]" in p for p in problems), problems
        forged = dict(row, status="finished", failure_class="none", passed=True, score=0.4, problems=[])
        assert runner.verify_run(lt3, forged, out, allow_legacy_count=legacy)
    args = ["verify", str(out)] + (["--allow-legacy-count"] if legacy else [])
    assert (main(args) == 0) == ok


def test_a_slice_that_ends_the_match_must_be_the_last_and_agree_with_match_end(lt3, tmp_path, monkeypatch):
    """Astra's re-signed fixture: slice 12 claims a lord death at 2550, the match runs on to the tick cap at 6000."""
    stop_early(monkeypatch, 2400, 150)
    out, row = _early_close_row(lt3, tmp_path, monkeypatch)
    path = out / f"{row['run']}.jsonl"
    entries = rows(path)
    s12 = next(e for e in entries if e.get("kind") == "slice" and e.get("slice") == 12)
    s12["match_over"] = {"reason": "lord dead", "winner": 1}
    path.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in resign(entries, b"k" * 64)))
    forged = dict(row, status="finished", failure_class="none", passed=True, score=0.4, problems=[],
                  episode_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    (out / "results.jsonl").write_text(json.dumps(forged, sort_keys=True) + "\n")
    problems = runner.verify_run(lt3, forged, out)
    assert any("follows slice 12, which ended the match" in p for p in problems), problems
    assert main(["verify", str(out)]) == 1
    entries = entries[:entries.index(s12) + 1] + [e for e in entries if e.get("kind") == "match_end"]
    path.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in resign(entries, b"k" * 64)))
    forged["episode_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    problems = runner.verify_run(lt3, forged, out)  # cut after slice 12: the one match_end still says 6000, tick cap
    assert any("disagrees on the tick or outcome" in p for p in problems), problems


def test_transfer_variant_drives_play_prompt_and_verification(spec, tmp_path, monkeypatch):
    from eval.skills import base_scenario, scenario_bytes
    doc = json.loads(heldout_bytes())
    v = doc["challenges"]["lt-9"][0]
    v.update(base="pvp-ltn-std", stressor="bot:taxer", start_gold=444, peace_ticks=200, brief="Reach 180 tax.",
             objective=dict(spec["objective"], **{"pass": {"op": ">=", "value": 180}, "score": {"zero": 0, "full": 480}}))
    data = json.dumps(doc).encode()
    spec["variants"]["heldout_commitment"] = hashlib.sha256(data).hexdigest()
    captured = {}
    original = runner._agent

    def capture(effective, *args, **kwargs):
        original(effective, "llm", "stub")
        return original(effective, *args, **kwargs)

    monkeypatch.setattr("env.opponents.make_opponent", lambda *args, **kwargs: captured.update(kwargs))
    monkeypatch.setattr(runner, "_agent", capture)
    row = runner.run(spec, "testonly", "scripted:positive", tmp_path, heldout=data, container_factory=StubContainer)
    assert captured["system_prompt"].endswith(runner.brief_prompt(dict(spec, brief=v["brief"])))
    assert captured["scenario"] == json.loads(scenario_bytes(spec, v)) == dict(
        base_scenario(v["base"]), start_gold=444, peace_ticks=200, tick_budget=1400)
    assert (row["stressor"], row["passed"], row["score"]) == ("bot:taxer", False, 0.25)
    assert runner.verify_run(spec, row, tmp_path, data) == []
    assert runner.verify_run(spec, dict(row, stressor="none"), tmp_path, data)
    assert runner.verify_run(spec, dict(row, passed=True), tmp_path, data)


def test_previous_file_only_verifies_its_own_rows(spec, tmp_path, monkeypatch):
    old, new = heldout_bytes(), heldout_bytes("new")
    previous, current = (hashlib.sha256(raw).hexdigest() for raw in (old, new))
    spec["variants"]["heldout_commitment"] = previous
    row = runner.run(spec, "testonly", "scripted:positive", tmp_path, heldout=old, container_factory=StubContainer)
    spec["variants"].update(heldout_commitment=current, previous_commitments=[previous])
    assert runner.verify_run(spec, row, tmp_path, old) == []
    assert runner.verify_run(spec, row, tmp_path, new)
    assert runner.verify_run(spec, dict(row, heldout=current), tmp_path, old)
    with pytest.raises(runner.RunError, match="commitment"):
        runner.run(spec, "testonly", "scripted:negative", tmp_path, heldout=old, container_factory=StubContainer)
    monkeypatch.setattr("eval.skills.__main__.load", lambda: {"lt-9": spec})
    path = tmp_path / "old.json"
    path.write_bytes(old)
    assert main(["verify", str(tmp_path), "--heldout", str(path)]) == 0
