"""The economy tasks offer only build, demolish, set_tax and set_rations (their docs say so): trade, recruit, move and
attack are refused, so food cannot be bought and baked into "delivered" bread. python3 tools/allow_check.py"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
from crusader import CrusaderError  # noqa: E402  (real_smoke puts the SDK on the path)

rs.SIDE = "allow-check"
out = []
for task in ("econ-food-rate-real", "crisis-recovery-real", "econ-tax-floor-real"):
    sdk = rs.fresh_bridge(task)
    for name, call in (("trade", lambda: sdk.trade("flour", 5)), ("recruit", lambda: sdk.recruit("archer", 1)),
                       ("move", lambda: sdk.move([1], 200, 200)), ("attack", lambda: sdk.attack([1], 2))):
        try:
            call()
            out.append((f"{task} {name} refused", False))
        except CrusaderError as e:
            out.append((f"{task} {name} refused", "not available in this task" in str(e)))
    sdk.set_tax(0)
    out.append((f"{task} set_tax works", True))
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
ok = all(v for _, v in out)
print("ALLOW-CHECK", "PASS" if ok else "FAIL", "; ".join(n for n, v in out if not v) or f"{len(out)} checks")
sys.exit(0 if ok else 1)
