"""M0 mvm-spike checks (model vs model: player 2 driven through the game's own command path), dispatched from
tools/real_smoke.py. Run on the droplet from the repo root (docs/re-findings-mvm.md has the findings).

  python3 tools/real_smoke.py p2-aioff      player 2's AI switched off in-frame: 3 months with no commands, P2 builds and
                                           recruits nothing; the counterfactual (AI left on) builds
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import real_smoke as rs  # noqa: E402

g = rs.g
MONTH = 800
AI_ARRAY = 0x0191DE7C          # GameSynchronyState.currentAIArray int[9] (GSS+0x714); slot 2 = 0x0191DE84
FULL_ID = 0x0191DE10           # GameSynchronyState.currentPlayerFullIDArray int[9] (GSS+0x6A8); -1 = no human
PEASANT, LORD = 1, 55


def player_base(p):
    """Player p's PlayerData record (p1 = 0x0115F7EC, stride 0x39F4)."""
    return 0x0115BDF8 + p * g.STRIDE


def ai_off(pid, p=2):
    """Switch player p's AI off with in-frame writes at the mailbox point (never a host write mid-frame): the AI slot,
    the record's aiType (+0x2300). isAIPlayer(p) also needs currentPlayerFullIDArray[p] == -1, which stays as it is."""
    g.ui_write(AI_ARRAY + 4 * p, 0, pid=pid)
    g.ui_write(player_base(p) + 0x2300, 0, pid=pid)


def skirmish(seed=1):
    """Cold container, the skirmish save (bench-skirmish-v1, Inches Apart vs the Rat) loaded and paused at its first tick."""
    rs.cold_container()
    game = g.Game(json.loads((ROOT / "bridge/scenarios/skirmish-ai-real.json").read_text()), seed=seed)
    return game.pid


def p2_snapshot(pid, p=2):
    t = g.Terrain(pid)
    blds = {b["id"]: b["type"] for b in g.buildings(pid, t) if b["owner"] == p}
    soldiers = [u for u in g.units(pid) if u["owner"] == p and u["type"] not in (PEASANT, LORD)]
    return blds, soldiers


def _aioff_run(off, months=3):
    pid = skirmish()
    if off:
        ai_off(pid)
    slot, ait = g.i32(pid, AI_ARRAY + 8), g.i32(pid, player_base(2) + 0x2300)
    b0, s0 = p2_snapshot(pid)
    g.advance(months * MONTH, pid=pid)
    b1, s1 = p2_snapshot(pid)
    new_b = {k: v for k, v in b1.items() if k not in b0}
    new_s = len({u["uid"] for u in s1} - {u["uid"] for u in s0})
    rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    return {"slot": slot, "aiType": ait, "b0": len(b0), "new_buildings": len(new_b), "new_soldiers": new_s,
            "new_types": sorted(set(new_b.values()))}


def cmd_p2_aioff(a):
    off, on = _aioff_run(True), _aioff_run(False)
    ok = (off["slot"] == 0 and off["aiType"] == 0 and off["new_buildings"] == 0 and off["new_soldiers"] == 0
          and on["new_buildings"] > 0)
    print(f"P2-AIOFF {'PASS' if ok else 'FAIL'} ai off {off}; counterfactual ai on {on}")
    sys.exit(0 if ok else 1)


MVM_CMDS = {"p2-aioff": cmd_p2_aioff}
