"""Match report: one self-contained HTML page per match, from files only (no game needed).

  python3 tools/mvm_report.py match --telemetry T.telemetry.json.gz --log LOG.jsonl [--trace TRACE.jsonl] --out R.html
  python3 tools/mvm_report.py facts --telemetry T.telemetry.json.gz --log LOG.jsonl      the computed facts as JSON

Inputs: the telemetry of a replay (tools/mvm_telemetry.py), the match's signed log (orders, results, alerts) and,
when the match was played with MVM_LLM_TRACE, what each model saw and said. The page has the verdict, computed
facts per seat, key moments, curves and a map viewer that replays the match from the file: drag to pan, wheel to
zoom, scrub or play the timeline. The page template is tools/mvm_report_page.html.
"""
import argparse
import gzip
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def label(policy):
    name = policy.split("/")[-1].replace("claude-", "") if policy.startswith("llm:") else policy
    return " ".join(w.capitalize() for w in name.split("-"))


def kind(t):
    return "lord" if t == "lord" else "soldier" if isinstance(t, str) else "other"


def facts(tel, log):
    meta, frames = tel["meta"], tel["frames"]
    names = {1: label(meta["p1"]), 2: label(meta["p2"])}
    keeps = {}
    for b in tel["buildings"][0][1]:
        if b[1] == "keep":
            keeps[b[2]] = (b[3], b[4])  # centre of its footprint

    def near(u, v, p, radius=30):  # in 8-pixel units: a cell is 2 wide, 1 tall
        ku, kv = keeps[p]
        return (2 * (u - ku)) ** 2 + (v - kv) ** 2 <= radius ** 2

    ticks = [f[0] for f in frames]
    last_lord_frame = {p: max((i for i, (_, units) in enumerate(frames)
                               if any(unit[1] == "lord" and unit[2] == p for unit in units)), default=-1)
                       for p in (1, 2)}
    soldiers, lord, seen, last = {1: [], 2: []}, {1: [], 2: []}, {}, {}
    for i, (t, units) in enumerate(frames):
        n, hp = {1: 0, 2: 0}, {p: (lord[p][-1] if lord[p] and i < last_lord_frame[p] else 0)
                                    for p in (1, 2)}
        for uid, typ, owner, u, v, h in units:
            if owner in (1, 2):
                if kind(typ) == "soldier":
                    n[owner] += 1
                    seen.setdefault(uid, (i, typ, owner))
                    last[uid] = (i, u, v)
                elif typ == "lord":
                    hp[owner] = h
        for p in (1, 2):
            soldiers[p].append(n[p])
            lord[p].append(hp[p])
    full = {p: max(lord[p]) or 1 for p in (1, 2)}
    lord = {p: [round(100 * h / full[p], 1) for h in lord[p]] for p in (1, 2)}
    # a soldier that is gone before the last frame died (or was disbanded); where it was last seen says how
    deaths = []
    for uid, (i, u, v) in last.items():
        if i < len(frames) - 1:
            owner = seen[uid][2]
            where = "home" if near(u, v, owner) else "enemy keep" if near(u, v, 3 - owner) else "field"
            deaths.append([frames[min(i + 1, len(frames) - 1)][0], owner, u, v, where])
    deaths.sort()
    orders = {1: [], 2: []}
    for e in log:
        if e.get("kind") == "command":
            r = e.get("result", {})
            orders[e["player"]].append({"tick": e["tick"], "slice": e["slice"], "cmd": e["cmd"], "args": e["args"],
                                        "ok": bool(r.get("ok")), "error": r.get("error")})
    alerts = [e for e in log if e.get("kind") == "event" and e.get("type") == "match_alert"]
    per = {}
    moments = []
    for p in (1, 2):
        o = orders[p]
        ok = [x for x in o if x["ok"]]
        recruits = sum(x["args"].get("count", 1) for x in ok if x["cmd"] == "recruit")
        first_attack = next((x["tick"] for x in ok if x["cmd"] == "attack"), None)
        peak = max(soldiers[p])
        peak_tick = ticks[soldiers[p].index(peak)]
        arrive = None
        for i, (t, units) in enumerate(frames):
            if sum(1 for u in units if u[2] == p and kind(u[1]) == "soldier" and near(u[3], u[4], 3 - p)) >= 5:
                arrive = t
                break
        hit = next((ticks[i] for i, h in enumerate(lord[p]) if h < 100), None)
        half = next((ticks[i] for i, h in enumerate(lord[p]) if h < 50), None)
        dead = [d for d in deaths if d[1] == p]
        builds = {}
        for x in ok:
            if x["cmd"] == "build":
                builds[x["args"]["building"]] = builds.get(x["args"]["building"], 0) + 1
        per[p] = {"name": names[p], "orders": len(o), "refused": len(o) - len(ok), "recruited": recruits, "builds": builds,
                  "first_attack_order": first_attack, "army_peak": peak, "army_peak_tick": peak_tick,
                  "arrived_at_enemy_keep": arrive, "lord_first_hit": hit, "lord_below_half": half,
                  "lord_health_end": lord[p][-1], "soldiers_lost": len(dead),
                  "lost_at": {w: sum(1 for d in dead if d[4] == w) for w in ("home", "field", "enemy keep")},
                  "soldiers_end": soldiers[p][-1],
                  "attack_orders": sum(1 for x in ok if x["cmd"] == "attack"),
                  "lord_alerts": sum(1 for a in alerts if a["player"] == p and a.get("text", "").startswith("Own lord"))}
        s = f"Seat {p} ({names[p]})"
        if first_attack is not None:
            n = len(next(x for x in ok if x["cmd"] == "attack")["args"].get("unit_ids", []))
            moments.append([first_attack, p, f"{s} gives its first attack order ({n} units)"])
        moments.append([peak_tick, p, f"{s} army peaks at {peak} soldiers"])
        if arrive is not None:
            moments.append([arrive, p, f"{s} soldiers reach the enemy keep"])
        if hit is not None:
            moments.append([hit, p, f"{s} lord takes his first damage"])
        if half is not None:
            moments.append([half, p, f"{s} lord falls below half health"])
    end = ticks[-1]
    w = meta.get("winner")
    verdict = (f"{names[w]} (seat {w}) won: {meta['reason']} at tick {meta['ticks']}" if w else
               f"Draw: {meta['reason']} at tick {meta['ticks']}")
    moments.append([end, w or 0, verdict])
    moments.sort()
    return {"meta": meta, "names": names, "verdict": verdict, "seats": per, "moments": moments, "keeps": keeps,
            "series": {"ticks": ticks, "soldiers": soldiers, "lord": lord}, "deaths": deaths, "orders": orders}


def load(a):
    tel = json.load(gzip.open(a.telemetry, "rt"))
    log = [json.loads(line) for line in open(a.log)]
    return tel, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("match", "facts"))
    ap.add_argument("--telemetry", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--trace")
    ap.add_argument("--film", help="name of the match film to mention on the page")
    ap.add_argument("--out")
    a = ap.parse_args()
    tel, log = load(a)
    f = facts(tel, log)
    if a.cmd == "facts":
        print(json.dumps({k: f[k] for k in ("meta", "verdict", "seats", "moments")}, indent=1))
        return
    notes = []
    if a.trace:
        players = {1: tel["meta"]["p1"].removeprefix("llm:"), 2: tel["meta"]["p2"].removeprefix("llm:")}
        for line in open(a.trace):
            t = json.loads(line)
            # a run's trace holds every match of the run: keep this match's lines (by id, or by model and seat)
            if t.get("match_id", tel["meta"]["match_id"]) != tel["meta"]["match_id"] or players.get(t["player"]) != t["model"]:
                continue
            notes.append({"player": t["player"], "turn": t["turn"], "tick": t["saw"]["state"].get("tick"), "note": t["note"]})
    data = {"facts": f, "grid": tel["grid"], "frames": tel["frames"], "buildings": tel["buildings"],
            "economy": tel["economy"], "notes": notes, "film": a.film}
    page = (HERE / "mvm_report_page.html").read_text()
    title = f"{f['names'][1]} vs {f['names'][2]}"
    page = page.replace("__TITLE__", title).replace("/*__DATA__*/null", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))
    Path(a.out).write_text(page)
    print(f"REPORT {a.out} {len(page) // 1024} KB")


if __name__ == "__main__":
    main()
