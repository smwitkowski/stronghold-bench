#!/usr/bin/env python3
"""Offline checks for the castle2 league policy and its results table."""
import argparse
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
__import__("sys").path.insert(0, str(ROOT / "bridge"))


def check_registration():
    tree = ast.parse((ROOT / "tools/mvm_league.py").read_text())
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ("POLICY_NAMES", "EXTRA_POLICIES"):
                    values[target.id] = ast.literal_eval(node.value)
    return all(name in values.get("EXTRA_POLICIES", ()) and name not in values.get("POLICY_NAMES", ())
               for name in ("castle2", "siege"))


def check_doc(results, doc):
    rows = [json.loads(line) for line in Path(results).read_text().splitlines() if line.strip()]
    if len(rows) != 6 or any("error" in r or {r.get("p1"), r.get("p2")} != {"castle2", "rush"} for r in rows):
        return False
    if {(r.get("seed"), r.get("p1"), r.get("p2")) for r in rows} != {
        (seed, p1, p2) for seed in (1, 2, 3) for p1, p2 in (("castle2", "rush"), ("rush", "castle2"))
    }:
        return False
    text = Path(doc).read_text()
    section = text.split("## Castle2 vs rush", 1)[1].split("\n## ", 1)[0]
    table = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in section.splitlines() if line.startswith("| ")]
    head = table[0]
    body = [row for row in table[1:] if not set(row[0]) <= set("-: ")]
    fields = ("seed", "p1", "p2", "winner", "reason", "ticks", "ring_closed")
    def expected(row):
        return tuple(str(row[k]) for k in fields)
    want = sorted(expected(row) for row in rows)
    got = sorted(tuple(row[head.index(k)] for k in fields) for row in body)
    ok = len(want) == 6 and want == got
    if not ok:
        print("results", want)
        print("doc    ", got)
    return ok


F2 = {"build_siege", "man", "unman", "buy_ammo", "throw_cow", "set_ladder", "dig_tunnel",
      "set_workshop_product", "set_building_active", "set_food_allowed", "building_info", "report"}


def referee_fixture():
    """Execute the actual referee methods with a minimal in-memory Game, not a game process."""
    import inspect
    import threading
    import time
    import types
    import sys
    import mvm_castle_check as castle

    class ToolError(Exception):
        pass

    class GameError(Exception):
        pass

    methods = castle.game_methods()
    fake = types.SimpleNamespace(tick=0, budget=200, decorations={})
    for name in F2:
        node = methods[name]
        # Preserve the real signature while making the method side-effect free.
        fn = ast.FunctionDef(name=name, args=node.args, body=[ast.Return(value=ast.Constant(value=None))],
                             decorator_list=[])
        module = ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[]))
        local = {}
        exec(compile(module, "fake_game", "exec"), local)
        setattr(fake, name, types.MethodType(local[name], fake))
    log = types.SimpleNamespace(write=lambda *a, **kw: None)
    ns = {"ToolError": ToolError, "GameError": GameError, "game": fake, "inspect": inspect,
          "time": time, "log": log, "API": {c: None for c in F2},
          "READS": {"report", "building_info"}, "match_order_cap": lambda ticks: ticks * 6 // 100,
          "match_own_half": lambda keeps, p, x, y: (x - keeps[p][0]) ** 2 <= (x - keeps[3-p][0]) ** 2}
    nodes = [n for n in castle.referee().body if isinstance(n, ast.FunctionDef) and
             n.name in {"call", "_validate_build_half", "_validate_peace", "_validate_target"}]
    # The real helper uses a module-level import, so install a fake module only for this fixture.
    real = types.SimpleNamespace(MOUNTS={"mangonel": 1}, footprint=lambda name: (0, 3))
    sys.modules["real_game"] = real
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "server.py", "exec"), ns)
    ref = types.SimpleNamespace(condition=threading.RLock(), ai_seat=None, over=None,
                                opened=time.monotonic(), timeout=10000, ready=set(), slice=0,
                                queues={1: [], 2: []}, hints={1: 200, 2: 200},
                                selections={1: [], 2: []}, inspect=inspect, peace=0,
                                keeps={1: (0, 0), 2: (20, 0)})
    for name in ("_validate_build_half", "_validate_peace", "_validate_target"):
        setattr(ref, name, types.MethodType(ns[name], ref))
    cls = castle.referee()
    peace = next(n for n in cls.body if isinstance(n, ast.Assign) and
                 any(getattr(t, "id", None) == "PEACE_REFUSED" for t in n.targets))
    ref.PEACE_REFUSED = ast.literal_eval(peace.value)
    policy = next(n for n in cls.body if isinstance(n, ast.Assign) and
                  any(getattr(t, "id", None) == "SIEGE_ECONOMY_COMMANDS" for t in n.targets))
    ref.SIEGE_ECONOMY_COMMANDS = frozenset(ast.literal_eval(policy.value.args[0]))
    ns["scenario"] = {"mvm": {"siege_economy": True}}
    return ref, ns, ToolError, methods


def sample_args(method):
    values = {"engineer_ids": [1], "unit_ids": [1], "engine": "catapult", "x": 3, "y": 0,
              "engine_id": 1, "building_id": 1, "weapon": "bows", "active": True,
              "food": "bread", "allowed": True, "page": "population"}
    required = method.args.args[1:len(method.args.args) - len(method.args.defaults)]
    return {arg.arg: values[arg.arg] for arg in required}


def check_gating():
    import mvm_castle_check as castle
    ref, ns, error, methods = referee_fixture()
    bad = []
    for cmd in sorted(F2):
        if cmd not in castle.level_commands(5) or cmd not in methods:
            bad.append(f"{cmd} missing at level 5")
            continue
        if "player" not in [a.arg for a in methods[cmd].args.args]:
            bad.append(f"Game.{cmd} lacks player")
            continue
        # Follow player-aware Game helpers called by this command, not only its entry point.
        pending, seen = [cmd], set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            node = methods[name]
            for branch in castle.seat_branches(node):
                bad.append(f"Game.{cmd} -> {name} branches on seat: {branch}")
            for call in ast.walk(node):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name) and call.func.value.id == "self"
                        and call.func.attr in methods):
                    helper = methods[call.func.attr]
                    if "player" in [arg.arg for arg in helper.args.args]:
                        pending.append(call.func.attr)
        for enabled in (False, True):
            for player in (1, 2):
                # Referee gates against the scenario, rather than a duplicated policy model.
                ns["scenario"] = {"mvm": {"siege_economy": enabled}}
                ref.siege_economy = enabled
                ref.queues = {1: [], 2: []}
                try:
                    args = sample_args(methods[cmd])
                    if "x" in args:
                        args["x"] = 3 if player == 1 else 15
                    ns["call"](ref, player, cmd, args)
                    if not enabled:
                        bad.append(f"{cmd} accepted without flag for seat {player}")
                except error as exc:
                    if enabled or str(exc) != f"{cmd} does not yet support player-aware execution":
                        bad.append(f"{cmd} seat {player} flag={enabled}: {exc}")
    for fn in castle.referee().body:
        if isinstance(fn, ast.FunctionDef) and fn.name in ("call", "_validate_build_half", "_validate_peace", "_validate_target", "_resolve"):
            bad.extend(f"referee {fn.name} branches on seat: {b}" for b in castle.seat_branches(fn))
    for b in bad:
        print("FAIL", b)
    return not bad


def check_rules():
    ref, ns, error, _ = referee_fixture()
    bad = []
    def expect(ok, player, cmd, args):
        try:
            ref._validate_build_half(player, cmd, args)
            accepted = True
        except error:
            accepted = False
        if accepted != ok:
            bad.append(f"half: seat {player} {cmd} {args}, expected {ok}")
    for player, own, far in ((1, 3, 15), (2, 15, 3)):
        for cmd, args in (("build_siege", {"engine": "catapult"}), ("dig_tunnel", {}),
                          ("build", {"building": "mangonel"})):
            for x, ok in ((own, True), (far, False)):
                expect(ok, player, cmd, dict(args, x=x, y=0))
        # A tent whose origin is at the border may still cross it.
        crossing = 9 if player == 1 else 8
        expect(False, player, "build_siege", {"engine": "catapult", "x": crossing, "y": 0})
        for cmd in ("set_ladder", "throw_cow"):
            expect(True, player, cmd, {"x": far, "y": 0})
        ns["scenario"]["mvm"]["siege_economy"] = False
        expect(False, player, "build", {"building": "mangonel", "x": own, "y": 0})
        ns["scenario"]["mvm"]["siege_economy"] = True
    ref.peace = 100
    for p in (1, 2):
        for cmd in ("set_ladder", "dig_tunnel", "throw_cow", "fill_moat"):
            try:
                ref._validate_peace(p, cmd, {})
                bad.append(f"peace: seat {p} {cmd} accepted")
            except error:
                pass
    # Exercise queue accounting through the real call method, including rejection at the cap.
    ref.peace = 0
    ref.siege_economy = True
    ns["scenario"]["mvm"]["siege_economy"] = True
    methods = referee_fixture()[3]
    for player in (1, 2):
        for cmd in sorted(F2 - {"building_info", "report"}):
            args = sample_args(methods[cmd])
            if "x" in args:
                args["x"] = 3 if player == 1 else 15
            ref.queues = {1: [], 2: []}
            try:
                for _ in range(12):
                    ns["call"](ref, player, cmd, args)
                if sum(n for _, _, n in ref.queues[player]) != 12:
                    bad.append(f"cap: {cmd} did not count as one order")
                try:
                    ns["call"](ref, player, cmd, args)
                    bad.append(f"cap: seat {player} {cmd} accepted order 13")
                except error as exc:
                    if "order cap exceeded" not in str(exc):
                        bad.append(f"cap: unexpected refusal for {cmd}: {exc}")
            except error as exc:
                bad.append(f"cap: seat {player} {cmd} refused before cap: {exc}")
    for b in bad:
        print("FAIL", b)
    return not bad


def check_audit():
    text = (ROOT / "docs/re-findings-mvm.md").read_text()
    section = text.split("## F2 siege and economy audit", 1)[1].split("\n## ", 1)[0]
    rows = [line.split("|") for line in section.splitlines() if line.startswith("|")]
    expected = F2 | {"mounted engines"}
    found = {}
    for row in rows:
        if len(row) < 5:
            continue
        name = row[1].strip().strip("`")
        if name in expected:
            found.setdefault(name, []).append(row)
    bad = []
    for name in sorted(expected):
        entries = found.get(name, [])
        if len(entries) != 1:
            bad.append(f"{name}: expected one row, found {len(entries)}")
        elif not all(cell.strip() for cell in entries[0][2:5]) or "mvm-" not in entries[0][-2].lower():
            bad.append(f"{name}: missing route, seat 2 detail, or smoke")
    if "Findings" not in section:
        bad.append("missing Findings")
    for issue in bad:
        print("FAIL audit", issue)
    return not bad


def check_siege_doc(results, doc):
    rows = [json.loads(line) for line in Path(results).read_text().splitlines() if line.strip()]
    if len(rows) != 6 or any("error" in r or (r.get("p1"), r.get("p2")) not in
                             (("siege", "castle2"), ("castle2", "siege")) for r in rows):
        return False
    if {(r.get("seed"), r.get("p1"), r.get("p2")) for r in rows} != {
        (seed, p1, p2) for seed in (1, 2, 3) for p1, p2 in (("siege", "castle2"), ("castle2", "siege"))}:
        return False
    section = Path(doc).read_text().split("## Siege vs castle2", 1)[1].split("\n## ", 1)[0]
    table = [[c.strip() for c in line.strip().strip("|").split("|")]
             for line in section.splitlines() if line.startswith("| ")]
    head = table[0]
    body = [row for row in table[1:] if not set(row[0]) <= set("-: ")]
    fields = ("seed", "p1", "p2", "winner", "reason", "ticks", "engines")
    def expected(row):
        seat = "1" if row["p1"] == "siege" else "2"
        engines = row["orders"][seat]["engines"]
        if type(engines) is not int or engines < 0:
            raise ValueError("siege engines must be a nonnegative integer")
        return tuple(str(engines if k == "engines" else row[k]) for k in fields)
    want = sorted(expected(row) for row in rows)
    got = sorted(tuple(row[head.index(k)] for k in fields) for row in body)
    if want != got:
        print("results", want, "doc", got)
    return want == got


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--castle2-doc", nargs=2, metavar=("RESULTS", "DOC"))
    group.add_argument("--siege-doc", nargs=2, metavar=("RESULTS", "DOC"))
    group.add_argument("--rules", action="store_true")
    group.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    label = ("CASTLE2-DOC" if args.castle2_doc else "SIEGE-DOC" if args.siege_doc else
             "MVM-SIEGE-RULES" if args.rules else "MVM-SIEGE-AUDIT" if args.audit else "MVM-SIEGE-CHECK")
    try:
        ok = (check_doc(*args.castle2_doc) if args.castle2_doc else
              check_siege_doc(*args.siege_doc) if args.siege_doc else
              check_rules() if args.rules else check_audit() if args.audit else
              check_registration() and check_gating())
    except (OSError, ValueError, KeyError, IndexError, SyntaxError, TypeError, AttributeError) as exc:
        print("FAIL", exc)
        ok = False
    print(label, "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
