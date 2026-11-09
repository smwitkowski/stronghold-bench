import sys
sys.path[:0] = ["tools", "sdk"]
from mvm_bots import RushBot, EconomyBot
from crusader import CrusaderError
class Fake:
 def __init__(self): self.orders=[]; self.stage=0
 def state(self):
  return {"gold": 800, "idle_peasants": 4, "buildings": [] if not self.stage else [{"type":"mercenary_post"}], "units":[{"id":1,"owner":1,"type":"lord","x":30,"y":40}] + ([{"id":2,"owner":1,"type":"arabian_swordsman"}] if self.stage else []), "minimap":[[100,100,2]]}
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
e=EconomyBot(1); e.step(f); e.resolved({"results":[{"ok":True}]}); e.step(f); e.resolved({"results":[{"ok":True}]}); assert f.orders[-1]==("rations",("normal",))
class Reject(Fake):
 def build(self,*a): raise CrusaderError("refused")
r=RushBot(1); r.step(Reject()); assert r.refused==1 and r.accepted==0 and not r.pending
print("BOT-OFFLINE PASS")
