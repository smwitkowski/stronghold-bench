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
    def set_gate(self, *args): self.orders.append(("set_gate", args))
    def move(self, *args): self.orders.append(("move", args))
    def map(self, *args): return "\n".join(["." * 400] * 400)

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
f.data.update(tick=4800, peace_ticks_left=0)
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
# A batch starts only after peace; outside swordsmen alone attack.
z = CastleAssaultBot(); v = Fake(); z._plan = b._plan; z.error = "castle2 halted"; z.ring_done = True
v.data["buildings"] += [{"id": 55, "type": "mercenary_post", "x": 70, "y": 49},
                        {"id": 56, "type": "gatehouse", "x": 48, "y": 58}]
v.data.update(tick=4799, peace_ticks_left=1, idle_peasants=0)
inside = [{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 50, "y": 50} for i in range(8)]
enemy = {"id": 99, "owner": 2, "type": "lord", "x": 140, "y": 50, "health": 100}
v.data["units"] = inside + [enemy]
z.step(v); assert not v.orders
v.data.update(tick=4800, peace_ticks_left=0); z.step(v)
assert ("set_gate", (56, True)) in v.orders
move = next(args for name, args in v.orders if name == "move")
assert move[0] == list(range(8)) and (move[1] < 40 or move[1] > 60 or move[2] < 40 or move[2] > 60)
assert z.sorties == 1 and z.attack_started_tick is None and z.attack_orders_accepted == 0
z.resolved({"results": [{"ok": True} for _ in z.pending]}); v.orders.clear()
for unit in inside: unit.update(x=50, y=64)
v.data["units"] = inside + [{"id": 40, "owner": 1, "type": "arabian_swordsman", "x": 50, "y": 50}, enemy]
v.data["tick"] = 5000; z.step(v)
assert ("set_gate", (56, False)) in v.orders
assert ("attack", (list(range(8)), 99)) in v.orders
assert z.gate_open_ticks == 200 and z.swords_outside_max == 8
assert z.attack_started_tick == 5000 and z.attack_orders_accepted == 1
z.resolved({"results": [{"ok": True} for _ in z.pending]}); assert z.attack_orders_executed == 1
# A batch that does not get out is closed after the timeout.
w = CastleAssaultBot(); u = Fake(); w._plan = b._plan; w.error = "castle2 halted"; w.ring_done = True
u.data["buildings"] += [{"id": 55, "type": "mercenary_post", "x": 70, "y": 49},
                        {"id": 56, "type": "gatehouse", "x": 48, "y": 58}]
u.data.update(tick=4800, peace_ticks_left=0, idle_peasants=0,
              units=[{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 50, "y": 50} for i in range(8)])
w.step(u); w.resolved({"results": [{"ok": True} for _ in w.pending]}); u.orders.clear()
u.data["tick"] = 4800 + w.SORTIE_TICKS; w.step(u)
assert ("set_gate", (56, False)) in u.orders and w.gate_open_ticks == w.SORTIE_TICKS
w.resolved({"results": [{"ok": True} for _ in w.pending]}); u.orders.clear()
u.data["tick"] += 200; w.step(u)
assert ("set_gate", (56, True)) in u.orders and w.sorties == 2
# A blocked preferred rally uses a nearest free outside tile.
class Blocked(Fake):
    def map(self, *args):
        rows = ["." * 400 for _ in range(400)]
        rows[64] = rows[64][:50] + "#" + rows[64][51:]
        return "\n".join(rows)
y = CastleAssaultBot(); k = Blocked(); y._plan = b._plan; y.error = "castle2 halted"; y.ring_done = True
k.data["buildings"] += [{"id": 55, "type": "mercenary_post", "x": 70, "y": 49},
                        {"id": 56, "type": "gatehouse", "x": 48, "y": 58}]
k.data.update(tick=4800, peace_ticks_left=0, idle_peasants=0,
              units=[{"id": i, "owner": 1, "type": "arabian_swordsman", "x": 50, "y": 50} for i in range(8)])
y.step(k); rally = next(args[1:] for name, args in k.orders if name == "move")
assert abs(rally[0]-50) + abs(rally[1]-64) == 1 and rally != (50, 64)
print("HYBRID-OFFLINE PASS")
