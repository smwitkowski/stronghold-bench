#!/usr/bin/env python3
"""Offline checks of the referee's castle rules (F1, docs/mvm-match.md "Castle rules"), without bridge dependencies.

default        seat symmetry at sdk_level 5: the referee runs a command for a seat only when the Game method takes
               `player`, and nothing in the referee's command path branches on which seat asks, so a command is either
               accepted for both seats or refused for both. Castle commands are accepted; siege, mounted engines and
               economy controls are refused for both.
--rules        own-half rule for walls and moats, and one order per castle command (moat drags included).
--turtle-doc R D   the docs table of turtle matches equals results file R row for row (winner, reason, ticks).
"""
import ast
import json
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
SERVER = ast.parse((ROOT / "bridge/server.py").read_text())
GAME = ast.parse((ROOT / "bridge/real_game.py").read_text())

CASTLE = {"build", "build_wall", "delete_wall", "set_gate", "plan_moat", "dig_moat", "fill_moat", "light_pitch",
          "oil_duty", "pour_oil", "set_stance", "stop", "patrol", "disband", "move", "attack", "recruit"}
REFUSED = {"build_siege", "man", "unman", "buy_ammo", "throw_cow", "set_ladder", "dig_tunnel",  # siege (G3a)
           "set_building_active", "set_workshop_product", "set_food_allowed"}  # economy controls (G4)


READS = {"look", "events", "ascii_map", "select"}  # the referee serves these itself, per seat (not via a Game method)


def level_commands(level):
    """API commands server.py registers at sdk_level `level` (the @command() defs, inside `if LEVEL >= n` blocks)."""
    out = set()

    def walk(body, ok):
        for n in body:
            if isinstance(n, ast.FunctionDef) and ok and any(
                    isinstance(d, ast.Call) and getattr(d.func, "id", "") == "command" for d in n.decorator_list):
                out.add(n.name)
            elif isinstance(n, ast.If):
                t = n.test
                need = t.comparators[0].value if (isinstance(t, ast.Compare) and getattr(t.left, "id", "") == "LEVEL") else None
                walk(n.body, ok and (need is None or level >= need))
    walk(SERVER.body, True)
    return out


def game_methods():
    cls = next(n for n in GAME.body if isinstance(n, ast.ClassDef) and n.name == "Game")
    return {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}


def referee():
    return next(n for n in SERVER.body if isinstance(n, ast.ClassDef) and n.name == "MatchReferee")


def seat_branches(fn):
    """Comparisons of `player` with a literal seat number (player == 1, player != 2, ...)."""
    return [ast.unparse(n) for n in ast.walk(fn) if isinstance(n, ast.Compare)
            and any(isinstance(x, ast.Name) and x.id == "player" for x in [n.left, *n.comparators])
            and any(isinstance(x, ast.Constant) and x.value in (1, 2) for x in [n.left, *n.comparators])]


def check_symmetry():
    bad = []
    cmds = level_commands(5)
    methods = game_methods()
    takes = lambda c: c in methods and "player" in [a.arg for a in methods[c].args.args]
    method = {"attack_building": "attack"}
    accepted = {c for c in cmds if takes(method.get(c, c))}
    bad += [f"castle command {c} not accepted for both seats" for c in sorted(CASTLE - accepted)]
    # Exercise the real referee admission path with player-aware methods. The old
    # scenarios must still refuse these commands even after their Game signatures
    # gain a player parameter.
    class ToolError(Exception):
        pass

    import inspect
    import time
    call = next(n for n in referee().body if isinstance(n, ast.FunctionDef) and n.name == "call")
    fake_game = types.SimpleNamespace(**{c: (lambda *args, player=1, **kwargs: None) for c in REFUSED})
    ns = {"ToolError": ToolError, "GameError": ToolError, "game": fake_game, "API": cmds,
          "READS": READS, "scenario": {"mvm": {}}, "time": time,
          "log": types.SimpleNamespace(write=lambda *a, **kw: None)}
    exec(compile(ast.Module(body=[call], type_ignores=[]), "server.py", "exec"), ns)
    class Condition:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
    siege_commands = next(n.value for n in referee().body if isinstance(n, ast.Assign)
                          and any(getattr(t, "id", "") == "SIEGE_ECONOMY_COMMANDS" for t in n.targets))
    ref = types.SimpleNamespace(condition=Condition(), ai_seat=None, over=None, opened=time.monotonic(),
                                timeout=100, ready=set(), inspect=inspect,
                                SIEGE_ECONOMY_COMMANDS=eval(compile(ast.Expression(siege_commands), "server.py", "eval")))
    for c in sorted(REFUSED):
        for player in (1, 2):
            try:
                ns["call"](ref, player, c, {})
            except ToolError as exc:
                if str(exc) != f"{c} does not yet support player-aware execution":
                    bad.append(f"seat {player} {c} refused with unexpected error: {exc}")
            except Exception as exc:
                bad.append(f"seat {player} {c} did not hit the old refusal: {exc}")
            else:
                bad.append(f"seat {player} {c} should be refused on old scenarios")
    bad += [f"{c} missing at level 5" for c in sorted((CASTLE | REFUSED) - cmds)]
    # nothing on the referee's command path asks which seat it is (the keeps and queues are per seat by index)
    ref = referee()
    for fn in ref.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in ("call", "_validate_build_half", "_validate_peace",
                                                            "_validate_target", "end_turn"):
            bad += [f"referee {fn.name} branches on the seat: {s}" for s in seat_branches(fn)]
    # an accepted Game method may not quietly refuse seat 2 (mounted engines are refused earlier, for both seats)
    for c in sorted(accepted & CASTLE):
        for s in seat_branches(methods[method.get(c, c)]):
            if c == "build" and s == "player == 1":
                continue  # the MOUNTS branch: the referee refuses mounts for both seats before it (see --rules)
            bad.append(f"Game.{c} branches on the seat: {s}")
    print(f"player-aware Game methods at level 5: {sorted(accepted)}")
    print(f"refused for both seats without siege_economy: {sorted(REFUSED)}")
    for b in bad:
        print("FAIL", b)
    print("MVM-CASTLE-CHECK", "PASS" if not bad else "FAIL")
    return not bad


def check_rules():
    nodes = [n for n in SERVER.body if isinstance(n, ast.FunctionDef) and n.name in {"match_order_cap", "match_own_half"}]
    method = next(n for n in referee().body if isinstance(n, ast.FunctionDef) and n.name == "_validate_build_half")

    class ToolError(Exception):
        pass
    ns = {"ToolError": ToolError, "game": types.SimpleNamespace(decorations={"brazier": 1}),
          "scenario": {"mvm": {}}}  # old scenarios do not enable siege_economy
    exec(compile(ast.Module(body=nodes + [method], type_ignores=[]), "server.py", "exec"), ns)
    sys.modules["real_game"] = types.SimpleNamespace(footprint=lambda name: (0, {"house": 3, "lookout_tower": 3}[name]),
                                                     MOUNTS={"mangonel": 1})
    validate = ns["_validate_build_half"]
    ref = types.SimpleNamespace(keeps={1: (0, 0), 2: (20, 0)})  # the half line is x = 10
    bad = []

    def expect(ok, player, cmd, args):
        try:
            validate(ref, player, cmd, args)
            got = True
        except ToolError:
            got = False
        if got != ok:
            bad.append(f"{'refused' if ok else 'accepted'}: seat {player} {cmd} {args}")
    for p, own, far in ((1, 3, 15), (2, 17, 5)):  # each seat: inside its half, across the line, in the enemy's half
        expect(True, p, "build_wall", {"x1": own, "y1": 0, "x2": own, "y2": 9})
        expect(False, p, "build_wall", {"x1": own, "y1": 0, "x2": far, "y2": 0})
        expect(True, p, "plan_moat", {"x1": own, "y1": 2, "x2": own, "y2": 8})
        expect(False, p, "plan_moat", {"x1": own, "y1": 2, "x2": far, "y2": 2})
        expect(True, p, "dig_moat", {"x": own, "y": 3})
        expect(False, p, "dig_moat", {"x": far, "y": 3})
        expect(True, p, "build", {"building": "lookout_tower", "x": own, "y": 0})
        expect(False, p, "build", {"building": "lookout_tower", "x": far, "y": 0})
        expect(True, p, "build", {"building": "brazier", "x": own, "y": 0})
        expect(False, p, "build", {"building": "brazier", "x": far, "y": 0})
        expect(False, p, "build", {"building": "mangonel", "x": own, "y": 0})  # mounted engines: refused for both
    # the cap: one queue entry per castle command, whatever its drag length (only move counts its waypoints)
    submit = next(n for n in referee().body if isinstance(n, ast.FunctionDef) and n.name == "call")
    counts = [ast.unparse(n) for n in ast.walk(submit) if isinstance(n, ast.Assign)
              and any(getattr(t, "id", "") == "count" for t in n.targets)]
    if counts != ["count = 1 + (len(args.get('waypoints') or []) if cmd == 'move' else 0)"]:
        bad.append(f"order count is not one per command: {counts}")
    cap = ns["match_order_cap"]
    if [cap(t) for t in (25, 100, 200)] != [2, 6, 12]:
        bad.append("order cap changed")
    for b in bad:
        print("FAIL", b)
    print("MVM-CASTLE-RULES", "PASS" if not bad else "FAIL")
    return not bad


def check_turtle_doc(results, doc):
    rows = [json.loads(l) for l in open(results) if l.strip()]
    rows = [r for r in rows if "error" not in r and {r["p1"], r["p2"]} == {"castle", "rush"}]
    text = Path(doc).read_text()
    sec = text[text.index("## Turtle vs rush"):]
    sec = sec[:sec.find("\n## ", 5)] if "\n## " in sec[5:] else sec
    table = [[c.strip() for c in l.strip().strip("|").split("|")] for l in sec.splitlines() if l.startswith("| ")]
    head, body = table[0], [r for r in table[1:] if not set(r[0]) <= set("-: ")]
    want = sorted((str(r["seed"]), r["p1"], r["p2"], str(r["winner"]), str(r["reason"]), str(r["ticks"])) for r in rows)
    got = sorted(tuple(r[head.index(k)] for k in ("seed", "p1", "p2", "winner", "reason", "ticks")) for r in body)
    ok = len(want) == 6 and want == got
    if not ok:
        print("results", want)
        print("doc    ", got)
    print("TURTLE-DOC", "PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    a = sys.argv[1:]
    ok = check_rules() if a[:1] == ["--rules"] else check_turtle_doc(*a[1:3]) if a[:1] == ["--turtle-doc"] else check_symmetry()
    sys.exit(0 if ok else 1)
