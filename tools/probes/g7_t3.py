import os, sys, json, collections
sys.path.insert(0, "tools")
os.environ["BENCH_SIDE"] = "g7-probe"
import real_smoke as r
r.SIDE = "g7-probe"
sdk = r.fresh_bridge(sys.argv[1] if len(sys.argv) > 1 else "trail-3-v4")
s = sdk.state()
print({k: (v if not isinstance(v, (list, dict)) else type(v).__name__ + str(len(v))) for k, v in s.items()})
print("stock", s.get("stock") or s.get("goods"), "gold", s.get("gold"))
print("units", collections.Counter((u["owner"], u["type"]) for u in s["units"]))
print("buildings", collections.Counter(b["type"] for b in s["buildings"]))
print("keep", [ (b["id"], b["x"], b["y"]) for b in s["buildings"] if b["type"] in ("keep", "stockpile", "granary")])
print("enemy", json.dumps(s["enemy"])[:600])
print("allies", json.dumps(s.get("allies"))[:600])
r.subprocess.run(["docker", "rm", "-f", "g7-probe"], capture_output=True)
