#!/usr/bin/env python3
"""Offline checks of the referee cap and building-half rules, without bridge dependencies."""
import ast
from pathlib import Path
import sys
import types

source = Path(__file__).resolve().parents[1] / "bridge/server.py"
tree = ast.parse(source.read_text())
nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in
         {"match_order_cap", "match_own_half"}]
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MatchReferee")
method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_validate_build_half")
module = ast.Module(body=nodes + [method], type_ignores=[])
class ToolError(Exception):
    pass
ns = {"ToolError": ToolError, "game": types.SimpleNamespace(decorations={})}
exec(compile(module, str(source), "exec"), ns)
sys.modules["real_game"] = types.SimpleNamespace(footprint=lambda name: (0, {"house": 3}[name]), MOUNTS=set())
cap, half, validate = (ns[name] for name in ("match_order_cap", "match_own_half", "_validate_build_half"))
assert [cap(t) for t in (1, 25, 34, 100, 200)] == [2, 2, 3, 6, 12]
keeps = {1: (0, 0), 2: (10, 0)}
assert half(keeps, 1, 5, 0) and half(keeps, 2, 5, 0)
assert not half(keeps, 1, 6, 0) and not half(keeps, 2, 4, 0)
ref = types.SimpleNamespace(keeps=keeps)
validate(ref, 1, "build", {"building": "house", "x": 3, "y": 0})
try:
    validate(ref, 1, "build", {"building": "house", "x": 4, "y": 0})
except ToolError:
    pass
else:
    raise AssertionError("cross-boundary footprint accepted")
try:
    validate(ref, 2, "build_wall", {"x1": 6, "y1": 0, "x2": 4, "y2": 0})
except ToolError:
    pass
else:
    raise AssertionError("cross-boundary wall accepted")
print("MVM-CAP-RULES PASS")
