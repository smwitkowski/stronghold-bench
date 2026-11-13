"""Offline referee feature-gate and mounted-engine regression tests."""
import ast
import inspect
import sys
from pathlib import Path
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
server = ast.parse((ROOT / "bridge/server.py").read_text())
cls = next(n for n in server.body if isinstance(n, ast.ClassDef) and n.name == "MatchReferee")
commands = {"build_siege", "man", "unman", "buy_ammo", "throw_cow", "set_ladder", "dig_tunnel",
            "set_workshop_product", "set_building_active", "set_food_allowed", "building_info", "report"}


class ToolError(Exception):
    pass


class Condition:
    def __enter__(self): return self
    def __exit__(self, *args): return False


class RefereeGateTest(unittest.TestCase):
    def setUp(self):
        nodes = [n for n in server.body if isinstance(n, ast.FunctionDef) and n.name in ("match_order_cap", "match_own_half")]
        nodes += [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in ("call", "_validate_build_half")]
        game = types.SimpleNamespace(decorations={}, budget=1000, tick=100,
                                     **{c: (lambda *args, player=1, **kwargs: player) for c in commands})
        self.ns = {"ToolError": ToolError, "GameError": ToolError, "game": game,
                   "API": commands, "READS": {"building_info", "report"}, "scenario": {"mvm": {}},
                   "time": time, "log": types.SimpleNamespace(write=lambda *a, **kw: None)}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "server.py", "exec"), self.ns)
        self.ref = types.SimpleNamespace(condition=Condition(), ai_seat=None, over=None, opened=time.monotonic(),
            timeout=100, ready=set(), inspect=inspect, SIEGE_ECONOMY_COMMANDS=commands,
            keeps={1: (0, 0), 2: (20, 0)}, selections={1: [], 2: []},
            queues={1: [], 2: []}, hints={1: 200, 2: 200}, slice=0,
            _validate_peace=lambda *a: None, _validate_target=lambda *a: None)

    def test_report_registration_by_level_and_flag(self):
        block = next(n for n in server.body if isinstance(n, ast.If) and any(
            isinstance(child, ast.FunctionDef) and child.name == "report" for child in n.body))
        for level, mvm, flag, expected in ((4, True, True, False), (5, False, False, False),
                                            (5, True, False, False), (5, True, True, True),
                                            (6, False, False, True), (6, True, False, True)):
            registered = {}
            def command():
                def decorate(fn):
                    registered[fn.__name__] = fn
                    return fn
                return decorate
            ns = {"LEVEL": level, "MVM": mvm, "scenario": {"mvm": {"siege_economy": flag}},
                  "command": command, "game": self.ns["game"]}
            exec(compile(ast.Module(body=[block], type_ignores=[]), "server.py", "exec"), ns)
            with self.subTest(level=level, mvm=mvm, flag=flag):
                self.assertEqual(set(registered), {"report", "building_info"} if expected else set())

    def test_old_scenarios_preserve_exact_refusal_after_signature_changes(self):
        for cmd in commands:
            for seat in (1, 2):
                with self.subTest(cmd=cmd, seat=seat), self.assertRaises(ToolError) as e:
                    self.ns["call"](self.ref, seat, cmd, {})
                self.assertEqual(str(e.exception), f"{cmd} does not yet support player-aware execution")

    def test_flag_enables_both_seats(self):
        self.ns["scenario"]["mvm"]["siege_economy"] = True
        for cmd in commands:
            for seat in (1, 2):
                self.ref.queues[seat].clear()
                with self.subTest(cmd=cmd, seat=seat):
                    result = self.ns["call"](self.ref, seat, cmd, {})
                    if cmd in self.ns["READS"]:
                        self.assertEqual(result, seat)
                    else:
                        self.assertTrue(result["queued"])

    def test_mount_gate_and_own_half(self):
        real = types.SimpleNamespace(MOUNTS={"mangonel": 1}, footprint=lambda name: (0, 1))
        with patch.dict("sys.modules", {"real_game": real}):
            for seat, own, enemy in ((1, 2, 18), (2, 18, 2)):
                args = {"building": "mangonel", "x": own, "y": 0}
                with self.assertRaises(ToolError) as e:
                    self.ns["_validate_build_half"](self.ref, seat, "build", args)
                self.assertEqual(str(e.exception), "mangonel is not available in referee matches yet (refused for both seats)")
                self.ns["scenario"]["mvm"]["siege_economy"] = True
                self.ns["_validate_build_half"](self.ref, seat, "build", args)
                with self.assertRaises(ToolError):
                    self.ns["_validate_build_half"](self.ref, seat, "build", {**args, "x": enemy})
                self.ns["scenario"]["mvm"].clear()


if __name__ == "__main__":
    unittest.main()
