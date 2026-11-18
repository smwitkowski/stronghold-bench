import sys
sys.path[:0] = ["tools", "sdk"]
from mvm_bots import CastleAssaultBot, Castle2Bot, AssaultBot, POLICIES
from crusader import CrusaderError

class Fake:
    def __init__(self):
        self.orders = []
        self.data = {"tick": 4799, "peace_ticks_left": 1, "gold": 800, "idle_peasants": 3,
                     "buildings": [{"type": "keep", "x": 47, "y": 47}], "units": [], "minimap": []}
    def state(self): return self.data
    def find_sites(self, building, limit=1, near=None):
        if not 1 <= limit <= 50:
            raise CrusaderError("limit must be 1..50")
        return [{"x": 60, "y": 49}, {"x": 70, "y": 49}, {"x": 101, "y": 49}]
    def _call(self, name, **kw):
        return {"home": [50, 50], "enemy": [150, 50]}
    def build(self, *args): self.orders.append(("build", args))
    def attack(self, *args): self.orders.append(("attack", args))
    def recruit(self, *args): self.orders.append(("recruit", args))
    def demolish(self, *args): self.orders.append(("demolish", args))
    def build_wall(self, *args): self.orders.append(("build_wall", args))

assert POLICIES["castle_assault"] is CastleAssaultBot
assert issubclass(CastleAssaultBot, Castle2Bot) and issubclass(CastleAssaultBot, AssaultBot)
b = CastleAssaultBot(); f = Fake()
b._plan = {"bounds": (40, 40, 60, 60), "lines": [((40, 40), (60, 40))],
           "gate": (48, 58), "towers": [(44, 39), (54, 39)]}
assert b._outside_post(f)
assert f.orders == [("build", ("mercenary_post", 70, 49))]
b.resolved({"results": [{"ok": True}]}); f.orders.clear()
# Exercise the real castle2 phase on the hybrid.
b._phase = "stockpiles"; b._stockpiles = 3
b.step(f)
assert b._phase == "market" and f.orders[0][1][0] == "market"
b.resolved({"results": [{"ok": True}]}); f.orders.clear()
# Move completed archers first, then demolish and observe removal before rebuilding.
b._phase = "defend"; b._stairs = True; b.ring_done = True
b._moved_ids = set(range(8))
f.data["buildings"].append({"id": 42, "type": "mercenary_post", "x": 48, "y": 48})
f.data["units"] = [{"id": i, "owner": 1, "type": "arabian_archer", "x": 50, "y": 50} for i in range(8)]
b.step(f); assert f.orders == [("demolish", (42,))]
b.resolved({"results": [{"ok": True}]}); f.orders.clear()
f.data["buildings"].pop(); b.step(f)
assert b.inside_post_demolished
assert f.orders == [("build", ("mercenary_post", 70, 49))]
b.resolved({"results": [{"ok": True}]}); f.orders.clear()
f.data["buildings"].append({"id": 43, "type": "mercenary_post", "x": 70, "y": 49})
# Avoid unrelated construction while exercising the actual assault implementation.
b.error = "fixture pauses construction"; b.ring_done = False
f.data["units"] = [{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 70, "y": 50} for i in range(8)] + [{"id": 99, "owner": 2, "type": "lord", "x": 140, "y": 50, "health": 100}]
b.step(f); assert not f.orders and b.attack_started_tick is None
f.data.update(tick=4800, peace_ticks_left=0); f.data["units"] = f.data["units"][1:]
b.step(f); assert not f.orders and b.attack_started_tick is None
f.data["units"].insert(0, {"id": 0, "owner": 1, "type": "arabian_swordsman", "x": 70, "y": 50})
b.step(f); assert f.orders == [("attack", (list(range(8)), 99))] and b.attack_started_tick == 4800
assert b.army_max == 8 and b.spawn_outside == 8 and b.spawn_inside == 0
# Submission refusal retains the inside post and requests the outside post.
class Refuse(Fake):
    def demolish(self, *args): raise CrusaderError("refused")
r = Refuse(); c = CastleAssaultBot(); c._plan = b._plan; c._phase = "defend"
c._stairs = True; c.ring_done = True; c._moved_ids = set(range(8))
r.data["buildings"].append({"id": 42, "type": "mercenary_post", "x": 48, "y": 48})
r.data["units"] = [{"id": i, "owner": 1, "type": "arabian_archer", "x": 50, "y": 50} for i in range(8)]
c.step(r)
assert c._demolish_failed and not c.inside_post_demolished
assert r.orders == [("build", ("mercenary_post", 70, 49))]
c.resolved({"results": [{"ok": True}]}); r.orders.clear()
r.data["buildings"].append({"id": 43, "type": "mercenary_post", "x": 70, "y": 49})
c.step(r); assert not any(name == "build" for name, _ in r.orders)
# A refused stairs execution halts castle2 but must not halt the hybrid.
h = CastleAssaultBot(); g = Fake(); h._plan = b._plan
h._phase = "defend"; h._stairs = True; h.ring_done = True
g.data.update(tick=2400, peace_ticks_left=2400)
h._wall(g, (45, 40), (45, 42), "stairs")
h.resolved({"results": [{"ok": False, "error": "the game did not place it"}]})
assert h.error and not h.pending
g.orders.clear(); h.step(g)
assert g.orders == [("build", ("mercenary_post", 70, 49))]
h.resolved({"results": [{"ok": True}]}); g.orders.clear()
# Even a later outside-site failure must not stop hybrid recruiting or attacking.
g.find_sites = lambda *args, **kwargs: []
assert not h._outside_post(g) and h.error == "no outside mercenary post site in own half"
g.data["buildings"].append({"id": 55, "type": "mercenary_post", "x": 70, "y": 49})
h.step(g); assert g.orders == [("recruit", ("arabian_swordsman", 3))]
h.resolved({"results": [{"ok": True}]}); g.orders.clear()
g.data.update(tick=4800, peace_ticks_left=0, idle_peasants=0)
g.data["units"] = ([{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 70, "y": 50} for i in range(8)] +
                   [{"id": 99, "owner": 2, "type": "lord", "x": 140, "y": 50, "health": 100}])
h.step(g); assert g.orders == [("attack", (list(range(8)), 99))]
assert h.attack_started_tick == 4800 and h.post_outside
# A hybrid-only SDK error is retained, and later turns can recover.
class Transient(Fake):
    def __init__(self):
        super().__init__()
        self.failure = "placement unavailable"
    def _call(self, name, **kw):
        if self.failure:
            raise CrusaderError(self.failure)
        return super()._call(name, **kw)
x = CastleAssaultBot(); q = Transient(); x._plan = b._plan
x.error = "castle2 halted"; x.ring_done = True
x.step(q); assert x.hybrid_error == "placement unavailable" and not q.orders
q.failure = "another failure"; x.step(q); assert x.hybrid_error == "placement unavailable"
q.failure = None; x.step(q)
assert q.orders == [("build", ("mercenary_post", 70, 49))]
try:
    q.find_sites("mercenary_post", limit=100)
    assert False, "invalid limit accepted"
except CrusaderError as exc:
    assert str(exc) == "limit must be 1..50"
print("HYBRID-OFFLINE PASS")
