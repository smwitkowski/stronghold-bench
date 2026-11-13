"""Offline referee checks without importing the running server."""
import ast
import sys
import types
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "bridge"))
tree = ast.parse((root / "bridge/server.py").read_text())
nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in {"MatchReferee", "match_own_half"}]
ns = {}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "server.py", "exec"), ns)
Ref = ns["MatchReferee"]

class Real(types.ModuleType):
    LORD_UID, STRIDE = 100, 4
    dead = set()
    @staticmethod
    def units(pid): return []
    @classmethod
    def lord_alive(cls, pid, uid, live, player): return uid == player * 10 and player not in cls.dead
    @staticmethod
    def skirmish_score(pid, player): return {"score": {1: 100, 2: 94}[player]}

real = Real("real_game")
sys.modules["real_game"] = real
ns["game"] = types.SimpleNamespace(pid=1, tick=0, budget=100)
ns["scenario"] = {"mvm": {}}
r = Ref.__new__(Ref)
r.lord_uids = {1: 10, 2: 20}
assert r._match_result() is None
Real.dead = {1}
assert r._match_result()["winner"] == 2
Real.dead = {2}
assert r._match_result()["winner"] == 1
Real.dead = {1, 2}
assert r._match_result()["winner"] is None
Real.dead = set()
ns["game"].tick = 100
assert r._match_result() == {"reason": "tick cap", "winner": 1}

previous = {"threats": {}, "enemies": {(2, 8): {"x": 31, "y": 10}}, "lord": None,
            "units": {}, "buildings": {}, "food": 1, "engines": set()}
now = dict(previous, threats={(2, 8): {"id": 2, "type": "archer", "x": 30, "y": 10}})
assert "entered territory" in r._alerts(previous, now)[0]
assert not r._alerts(now, now)
stationary = dict(previous, enemies={(2, 8): {"x": 30, "y": 10}})
assert not r._alerts(stationary, now)
real.Terrain = lambda pid: None
real.UNIT_NAMES = {"archer"}
real.ENGINE_NAMES = set()
real.FOODS = ("bread",)
real.buildings = lambda *args: [{"id": 1, "uid": 1, "owner": 1, "x": 10, "y": 10}]
real.units = lambda pid: [{"id": 2, "uid": 8, "owner": 2, "type": "archer", "hp": 5, "x": 20, "y": 10}]
real.read_state = lambda *args, **kwargs: {"stock": {"bread": 1}}
real.lord = lambda *args, **kwargs: None
ns["game"].bt_names = {}
r.keeps = {1: (10, 10), 2: (100, 100)}
r.cameras = {1: types.SimpleNamespace(contains=lambda *args: False)}
assert len(r._observation(1)["threats"]) == 1
real.units = lambda pid: [{"id": 2, "uid": 8, "owner": 2, "type": "archer", "hp": 5, "x": 45, "y": 10}]
assert not r._observation(1)["threats"]
print("MVM-REFEREE-LOGIC PASS results and camera-independent territory entry alerts")
