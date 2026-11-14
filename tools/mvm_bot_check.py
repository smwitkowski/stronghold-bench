import sys
sys.path[:0] = ["tools", "sdk"]
from mvm_bots import RushBot, RangedRushBot, EconomyBot, POLICIES
from crusader import CrusaderError
class Fake:
 def __init__(self, unit="arabian_swordsman"): self.orders=[]; self.stage=0; self.unit=unit
 def state(self):
  return {"gold": 800, "idle_peasants": 4, "buildings": [] if not self.stage else [{"type":"mercenary_post"}], "units":[{"id":1,"owner":1,"type":"lord","x":30,"y":40}] + ([{"id":2,"owner":1,"type":self.unit}] if self.stage else []), "minimap":[[100,100,2]]}
 def find_sites(self, building, limit=1, near=None): return [{"x": 20,"y":40}]
 def build(self,*a): self.orders.append(("build",a))
 def recruit(self,*a): self.orders.append(("recruit",a))
 def look(self,*a): return {"units":[{"id":9,"owner":2,"type":"lord"}]}
 def attack(self,*a): self.orders.append(("attack",a))
 def set_tax(self,*a): self.orders.append(("tax",a))
 def set_rations(self,*a): self.orders.append(("rations",a))
f=Fake(); b=RushBot(1); b.step(f); assert f.orders[0][0]=="build"; b.resolved({"results":[{"ok":True}]}); f.stage=1; b.step(f); assert [x[0] for x in f.orders]==["build","recruit","attack"]; b.resolved({"results":[{"ok":True},{"ok":False,"error":"test"}]}); assert b.effective=={"build":1,"recruit":1} and b.execution_refused=={"attack":1}
try: b.resolved({"results":[{"ok":True}]})
except ValueError: pass
else: raise AssertionError("result mismatch accepted")
assert POLICIES["ranged_rush"] is RangedRushBot
for policy, unit, gold, expected in ((RushBot, "arabian_swordsman", 239, 2),
                                     (RangedRushBot, "arabian_archer", 224, 2)):
 class RecruitFake(Fake):
  def state(self):
   state=super().state(); state["gold"]=gold; return state
 game=RecruitFake(unit); game.stage=1; bot=policy(1); bot.step(game)
 assert game.orders==[("recruit",(unit,expected)),("attack",([2],9))]
e=EconomyBot(1); e.step(f); e.resolved({"results":[{"ok":True}]}); e.step(f); e.resolved({"results":[{"ok":True}]}); assert f.orders[-1]==("rations",("normal",))
class Reject(Fake):
 def build(self,*a): raise CrusaderError("refused")
r=RushBot(1); r.step(Reject()); assert r.refused==1 and r.accepted==0 and not r.pending
print("BOT-OFFLINE PASS")
