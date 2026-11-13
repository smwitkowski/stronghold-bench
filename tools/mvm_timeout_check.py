"""Offline checks of the actual referee deadline and diagnostic dispatch."""
import ast
import inspect
import os
import sys
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))

source = (Path(__file__).resolve().parents[1] / "bridge/server.py").read_text()
tree = ast.parse(source)
cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MatchReferee")
class ToolError(Exception):
    pass
class Log:
    def __init__(self): self.entries = []
    def write(self, kind, **kwargs): self.entries.append((kind, kwargs))
log = Log()
game = SimpleNamespace(tick=7)
namespace = {"ToolError": ToolError, "threading": threading, "time": __import__("time"),
             "log": log, "game": game, "os": os, "API": {}, "scenario": {}}
exec(compile(ast.Module(body=[cls], type_ignores=[]), "server.py", "exec"), namespace)
Referee = namespace["MatchReferee"]

def referee(counts, ready=()):
    r = Referee.__new__(Referee)
    r.condition = threading.Condition()
    r.ai_seat = None
    r.peace = 0
    r.opened, r.timeout, r.slice = 0, 1, 4
    r.queues = {1: [("order", {}, 1)], 2: [("order", {}, 1)]}
    r.ready, r.timeouts, r.over = set(ready), dict(counts), None
    r.inspect = inspect
    def resolve():
        r.slice += 1
        r.opened = 100
    r._resolve = resolve
    return r

def check_deadlines():
    r = referee({1: 2, 2: 2})
    with patch.object(namespace["time"], "monotonic", return_value=2):
        try: r.call(1, "end_turn", {})
        except ToolError: pass
        else: raise AssertionError("late call accepted")
    assert r.over == {"reason": "simultaneous timeout", "result": "void"}
    assert r.timeouts == {1: 3, 2: 3} and r.queues == {1: [], 2: []}
    r = referee({1: 2, 2: 0}, ready=(2,))
    with r.condition: r._expire_turn()
    assert r.over == {"forfeit": 1} and r.timeouts == {1: 3, 2: 0}
    r = referee({1: 0, 2: 0})
    with patch.object(namespace["time"], "monotonic", return_value=2):
        try: r.call(1, "end_turn", {})
        except ToolError as e: assert "deadline" in str(e)
        else: raise AssertionError("late call advanced next turn")
    assert r.slice == 5 and r.timeouts == {1: 1, 2: 1}

def check_diagnostics():
    import sys
    fake = SimpleNamespace(units=lambda pid: [{"owner": 2}])
    r = referee({1: 0, 2: 0}); r.opened = 100
    namespace["game"] = SimpleNamespace(pid=1)
    with patch.dict(sys.modules, {"real_game": fake}), patch.object(namespace["time"], "monotonic", return_value=100):
        with patch.dict(os.environ, {"BENCH_MVM_DIAGNOSTICS": "1"}):
            assert r.call(1, "mvm_diagnostics", {"action": "units"}) == {"units": [{"owner": 2}]}
        with patch.dict(os.environ, {"BENCH_MVM_DIAGNOSTICS": "0"}):
            try: r.call(1, "mvm_diagnostics", {"action": "units"})
            except ToolError as e: assert "disabled" in str(e)
            else: raise AssertionError("disabled diagnostics accepted")

def check_ration_validation():
    r = referee({1: 0, 2: 0}); r.opened = 100
    r.hints = {1: 200, 2: 200}
    r.selections = {1: [], 2: []}
    namespace["game"] = SimpleNamespace(tick=7, budget=1000,
        set_rations=lambda level, player=1: None)
    namespace["API"] = {"set_rations": True}
    namespace["READS"] = set()
    namespace["match_order_cap"] = lambda ticks: 12
    r._validate_target = lambda *args: None
    with patch.object(namespace["time"], "monotonic", return_value=100):
        assert r.call(1, "set_rations", {"level": "normal"})["queued"]
        try: r.call(1, "set_rations", {"level": 1})
        except ToolError as e: assert "ration name" in str(e)
        else: raise AssertionError("numeric ration level accepted")

if __name__ == "__main__":
    check_deadlines(); check_diagnostics(); check_ration_validation()
    print("MVM-TIMEOUT PASS: simultaneous and single forfeits, late call, gated diagnostics")
