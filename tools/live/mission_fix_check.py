"""Live check of the 2026-11-03 mission fixes on trail-22: an order that includes your lord is refused, find_sites
defaults to your keep, month_end carries lord_hp, and state()["units"] holds no hp-0 unit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import real_smoke as rs  # noqa: E402

sdk = rs.fresh_bridge("trail-22")
from crusader import CrusaderError  # noqa: E402  (fresh_bridge puts the SDK on the path)
s = sdk.state()
lord = next(u for u in s["units"] if u["owner"] == 1 and u["type"] == "lord")
keep = next(b for b in s["buildings"] if b["type"] == "keep")
ok = True
try:
    sdk.move([lord["id"]], lord["x"] + 3, lord["y"])
    print("FAIL lord order accepted"); ok = False
except CrusaderError as e:
    print("lord order refused:", e)
site = sdk.find_sites("hovel", 1)[0]
far = abs(site["x"] - keep["x"]) + abs(site["y"] - keep["y"])
print("find_sites default", site, "keep", (keep["x"], keep["y"]), "distance", far)
ok &= far <= 30
sdk.advance(800)
month = [e for e in sdk.events(0) if e["type"] == "month_end"][-1]
print("month_end lord_hp", month.get("lord_hp"), "enemy_lord_hp", month.get("enemy_lord_hp"))
ok &= month.get("lord_hp", 0) > 0
dying = [u for u in sdk.state()["units"] if u["hp"] <= 0]
print("hp-0 units listed", len(dying))
ok &= not dying
print("MISSION-FIX", "PASS" if ok else "FAIL")
