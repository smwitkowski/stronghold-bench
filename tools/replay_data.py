"""Bundle one Harbor trial for tools/replay.html: its film, the film's video-time -> tick map, the month records,
the game orders and the agent's steps, each step placed at the game tick it happened at.
  python3 tools/replay_data.py TRIAL_DIR FILM.mp4 OUT_DIR [--title T]
Writes OUT_DIR/data.json and copies the film to OUT_DIR/film.mp4. Steps get the newest tick any earlier step's
output reported (state() / advance() print it), so a step shows up when the game reaches that tick."""
import argparse
import json
import re
import shutil
from pathlib import Path

TICK = re.compile(r"""['"]tick['"]\s*:\s*(\d+)""")


def steps(codex_txt):
    out, tick = [], 0
    for line in open(codex_txt):
        try:
            it = json.loads(line).get("item") or {}
        except ValueError:
            continue
        if json.loads(line).get("type") != "item.completed":
            continue
        k = it.get("type")
        if k == "agent_message":
            s = {"kind": "SAYS", "text": it.get("text", "")}
        elif k == "reasoning":
            s = {"kind": "THINKS", "text": it.get("text", "")}
        elif k == "command_execution":
            s = {"kind": "RUNS", "text": it.get("command", ""), "out": (it.get("aggregated_output") or "")[:3000]}
        elif k == "mcp_tool_call":
            res = it.get("result") or {}
            txt = " ".join(c.get("text", "") for c in (res.get("content") or []) if isinstance(c, dict))
            s = {"kind": "GAME", "text": f"{it.get('tool')} {json.dumps(it.get('arguments'))}", "out": txt[:3000]}
        else:
            continue
        s["tick"] = tick  # the step starts at the last tick seen; its own output may move time on
        out.append(s)
        seen = [int(x) for x in TICK.findall(s.get("out", ""))]
        if seen:
            tick = max(tick, max(seen))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("trial")
    p.add_argument("film")
    p.add_argument("out")
    p.add_argument("--title", default="")
    a = p.parse_args()
    trial, out = Path(a.trial), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ev = [json.loads(line) for line in open(trial / "artifacts/var/lib/bench/log.jsonl")]
    start = ev[0].get("start_game_tick", 0)
    det = json.loads((trial / "verifier/details.json").read_text())
    clock = json.loads(Path(a.film + ".ticks.json").read_text())
    data = {
        "title": a.title or ev[0].get("scenario"), "scenario": ev[0].get("scenario"),
        "outcome": det.get("outcome"), "end_month": det.get("end_month"), "end_tick": det.get("end_tick"),
        "months": [{k: e.get(k) for k in ("month", "tick", "gold", "popularity", "population", "tax", "tax_receipts",
                                          "food_stock", "army", "enemy_army")}
                   for e in ev if e.get("type") == "month_end"],
        "orders": [{k: e.get(k) for k in ("tick", "cmd", "args", "ok", "error")} for e in ev
                   if e["kind"] == "command" and e["cmd"] != "advance"],
        "steps": steps(trial / "agent/codex.txt") if (trial / "agent/codex.txt").exists() else [],
        "clock": [[t, max(0, k - start)] for t, k in clock],  # video seconds -> trial tick (0 = the start save)
    }
    (out / "data.json").write_text(json.dumps(data))
    shutil.copy(a.film, out / "film.mp4")
    print(f"{out}: {len(data['steps'])} steps, {len(data['orders'])} orders, {len(data['months'])} months, "
          f"{len(data['clock'])} clock samples")
