"""Rewind a saved two-seat match to a slice and play on from there.

`fork` replays a signed log's orders up to slice `at` in a fresh container, then either continues with the log's own
orders (policies=None, the exactness control) or hands both seats to scripted policies. The replayed part is compared
with the log slice by slice, so a fork that did not reach the logged position is refused, never scored.

Value of a position: the mean lord-health margin (seat 1's share minus seat 2's, -1..1) over several continuations.

    python -m eval.fork LOG --at 20 --policy press --delay 2 --image IMAGE
"""
import argparse
import json
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from env.container import BridgeContainer
from env.opponents import RushBot

from .replay import _READ_ONLY_CMDS, _episode, _submit_slice, check_bridge_protocol, protocol, unauthenticated
from .verify import read_log, verify

# Reads are skipped on replay, except `look`: it moves the camera, which decides what the next order may target.
SKIP = _READ_ONLY_CMDS - {"look"}
MAX_SLICES = 400  # of continuation; only a scenario without a tick budget could get there
PINS = ("scenario", "seed", "scenario_sha256", "tick", "tick_budget", "exe_sha256", "ucp3_version", "module_sha256",
        "save_sha256")
FIGHTERS = frozenset("archer crossbowman spearman pikeman maceman swordsman knight arabian_archer slave slinger assassin "
                     "horse_archer arabian_swordsman fire_thrower monk".split())


class PressBot(RushBot):
    """Buy `unit` with all the gold there is and send every fighter but `guard` of them at the enemy lord. Unlike the
    league's RushBot it takes over whatever army the position holds."""
    def __init__(self, player=1, unit="arabian_swordsman", cost=80, guard=0, delay=0):
        super().__init__(player)
        self.UNIT, self.COST, self.guard, self.delay = unit, cost, guard, delay
        self.keep = None

    def step(self, game):
        if self.turn < self.delay:
            self.turn += 1
            return
        super().step(game)

    def attack(self, game, state):
        buildings = {b.get("type") for b in state.get("buildings", [])}
        short = 10 - state.get("stock", {}).get("wood", 10)  # the post costs 10 wood; without it the gold buys nothing
        if "mercenary_post" not in buildings and "market" in buildings and short > 0:
            self.order(game, "trade", "wood", 5 if short <= 5 else 10)  # wood is sold in fives
        kinds = {u["id"]: u["type"] for u in state["own_units"]}  # complete even when a large army empties `units`
        units = sorted(i for i in kinds if kinds[i] in FIGHTERS)[self.guard:]
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]  # enemies outside the view only
        lord = self._lord(state)
        if not units or not (lord or dots or self.keep):
            return
        start = self.turn % len(dots) if dots else 0
        for x, y, _ in ([] if lord else ([self.keep] if self.keep else []) + dots[start:][:3]):
            lord = self._lord(game.look(x, y))
            if lord:
                self.keep = (lord["x"], lord["y"], 0)
                break
        if lord:
            ranged = [i for i in units if kinds[i] in ("archer", "crossbowman", "arabian_archer", "slinger",
                                                       "horse_archer", "fire_thrower")]
            for group in (ranged, [i for i in units if i not in ranged]):  # a mixed group's attack turns into a move
                if group:
                    self.order(game, "attack", group, lord["id"])
        else:
            x, y, _ = self.keep or dots[start]
            self.order(game, "move", units, x, y)

    def _lord(self, view):
        return next((u for u in view.get("units", []) + view.get("enemy_units", [])
                     if u.get("type") == "lord" and u.get("owner") not in (None, 0, self.player)), None)


# Continuations: both seats always get the same one, so the position, not the policy, decides the margin.
CONTINUATIONS = {
    "press": {},
    "archers": {"unit": "arabian_archer", "cost": 75},
    "guarded": {"guard": 10},
}


def end_turns(players, ends, stagger=0.0):
    """End every seat's turn at once, in the order of `ends`. stagger keeps the logged arrival order, which decides
    whose orders run first in logs from before flush_order was stamped."""
    with ThreadPoolExecutor(max_workers=len(ends)) as pool:
        futures = {}
        for seat, args in ends.items():
            if futures:
                time.sleep(stagger)
            futures[seat] = pool.submit(players[seat]._call, "end_turn", **args)
        return {seat: future.result() for seat, future in futures.items()}


def margin(end):
    """Seat 1's lord-health share minus seat 2's, from a signed match_end record."""
    summary = end.get("summary")
    if summary:
        share = [summary[p]["lord_hp"] / summary[p]["lord_max_hp"] for p in ("1", "2")]
    else:
        share = [end["outcome"]["health"][p] / end["outcome"]["full_health"][p] for p in ("1", "2")]
    return share[0] - share[1]


def position(state):
    """What one seat holds right now: the plain numbers a rewound value has to beat."""
    own = state["own_units"]
    army = [u for u in own if u["type"] in FIGHTERS]
    return {"lord_hp": next((u["hp"] for u in own if u["id"] == state.get("own_lord_id")), None),
            "army": len(army), "army_hp": sum(u["hp"] for u in army), "gold": state["gold"],
            "buildings": len(state["buildings"]), "population": state["population"]}


def first_difference(entries, replayed, upto):
    """None, or where the replayed log leaves the original within its first `upto` slices."""
    a, b = (next(e for e in log if e.get("kind") == "start") for log in (entries, replayed))
    for field in PINS:
        if a.get(field) != b.get(field):
            return f"start {field}"
    a, b = ([e for e in log if e.get("kind") == "slice"][:upto] for log in (entries, replayed))
    for x, y in zip(a, b):
        for field in ("slice", "fingerprint", "tick", "ticks_run", "match_over"):
            if x.get(field) != y.get(field):
                return f"slice {x['slice']} {field}"
    return None if len(b) == upto else f"slice count {len(b)}"


def fork(original, at, policies=None, *, key=None, image=None, container_factory=BridgeContainer, skip=SKIP):
    """Replay `original` (path or rows) through slice at-1, then play on to the end of the match.

    policies: None for the log's own orders, or a function seat -> policy with step(game) and resolved(result).
    Returns {"at", "difference", "same_ending", "outcome", "end_tick", "margin", ...}; difference is None only when
    the rewound position (for the control: the whole match and its ending) matches the log."""
    entries, start, slices = _episode(original, key)
    if key is None:
        audit = unauthenticated(entries)
        if not audit["valid"]:
            raise ValueError("invalid log: " + "; ".join(audit["errors"][:3]))
    if not 0 < at < len(slices):
        raise ValueError(f"at must be 1..{len(slices) - 1}")
    ends_logged = [e for e in entries if e.get("kind") == "match_end"]
    if len(ends_logged) != 1 or "error" in (ends_logged[0].get("outcome") or {}):
        raise ValueError("only finished matches can be forked")
    rules = protocol(start)
    stagger = 0.03 if rules["flush_order"] == "arrival" else 0.0
    began = time.monotonic()
    with container_factory(start["scenario_name"], start["seed"], image=image, **rules) as container:
        players = {}
        try:
            for seat in (1, 2):
                players[seat] = container.client(seat)
            check_bridge_protocol(players[1], start)
            for entry in slices if policies is None else slices[:at]:
                reply = end_turns(players, _submit_slice(entries, entry["slice"], players, skip, frozenset()), stagger)
                if reply[1].get("match_over"):  # in a fork, or early in a control, a mismatch reported below
                    break
            forked = policies is not None and not reply[1].get("match_over")
            held = {seat: position(players[seat].state()) for seat in players} if forked else None
            bots = {seat: policies(seat) for seat in players} if forked else {}
            for seat, bot in bots.items():
                bot.player = seat
            limit = MAX_SLICES
            while bots and not reply[1].get("match_over"):
                if not limit:
                    raise ValueError(f"the continuation did not end within {MAX_SLICES} slices")
                limit -= 1
                with ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(lambda seat: bots[seat].step(players[seat]), bots))
                reply = end_turns(players, {seat: {} for seat in players})
                for seat, bot in bots.items():
                    bot.resolved(reply[seat])
        finally:
            for player in players.values():
                player.close()
        with tempfile.TemporaryDirectory() as directory:
            container.logs(directory)
            paths = list(Path(directory).rglob("episode-*.jsonl"))
            if len(paths) != 1:
                raise ValueError("expected exactly one canonical log")
            replayed = read_log(paths[0])
        audit = verify(replayed, container.log_key)
        if not audit["valid"]:
            raise ValueError("the fork's own log does not verify: " + "; ".join(audit["errors"][:3]))
    end = next((e for e in replayed if e.get("kind") == "match_end"), None)
    if end is None or "error" in (end.get("outcome") or {}):
        raise ValueError("the fork has no result")
    logged = ends_logged[0]
    difference = first_difference(entries, replayed, len(slices) if policies is None else at)
    same_ending = end["outcome"] == logged["outcome"] and end["tick"] == logged["tick"]
    if policies is None and difference is None and not same_ending:
        difference = "ending"
    return {"at": at, "control": policies is None,
            "difference": difference, "same_ending": same_ending,
            "outcome": end["outcome"], "end_tick": end["tick"], "margin": round(margin(end), 6),
            "position": held,
            "logged_winner": logged["outcome"].get("winner"), "logged_slices": len(slices),
            "authenticated": key is not None, "seconds": round(time.monotonic() - began, 1)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("log")
    parser.add_argument("--at", type=int, required=True, help="slices to replay before the fork")
    parser.add_argument("--policy", choices=["original", *CONTINUATIONS], default="original")
    parser.add_argument("--delay", type=int, default=0, help="idle slices before the policy starts")
    parser.add_argument("--key-file", help="the log's signing key; without it the original is not authenticated")
    parser.add_argument("--image")
    args = parser.parse_args(argv)
    policies = None if args.policy == "original" else (
        lambda seat: PressBot(seat, delay=args.delay, **CONTINUATIONS[args.policy]))
    row = fork(args.log, args.at, policies, image=args.image,
               key=Path(args.key_file).read_text().strip() if args.key_file else None)
    print(json.dumps({**row, "policy": args.policy, "delay": args.delay}, sort_keys=True))
    return 0 if row["difference"] is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
