"""Arena, Campaign and efficiency results from a private manifest of saved, verified runs.

  python -m eval.results MANIFEST -o OUT_DIR [--pilot site/data/pilot.json] [--legacy-elo ELO.json]
      -> OUT_DIR/results.json (sanitized) and OUT_DIR/summary.md

MANIFEST is {"runs": [...]}; each run has id, cohort, track (arena | campaign), in_results, players {p1, p2},
scenario, seed, unit_id, status (finished | timeout | stopped | error), winner, reason, tiebreak, slices, requests,
cost {actual_cost}, verification {valid} and log {sha256}. Only runs with in_results true are used.

Arena rates only verified paired same-seed seat swaps where both legs finished (a unit_id with exactly two legs, seats
swapped): paired Bradley-Terry (eval.ratings, bootstrap over pairs) and exact sign tests. Unpaired finishes, timeouts,
budget stops and technical failures are counted, never rated, and a timeout is never a draw. Each cohort is rated on
its own: cohorts ran different revisions and prompts. Campaign is per lord. Cost is the runs' recorded actual_cost,
unfinished games included, so they count against efficiency. The output holds no paths, MACs, keys or transcripts.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from .ratings import paired_sign_test, rate

STATUSES = ("finished", "timeout", "stopped", "error")
OUTCOMES = ("lord_dead", "lord_health", "draw", "other")
LEGACY_LABEL = "legacy pilot (unpaired)"


def outcome(run):
    """A finished game's result class; None for a game that did not finish (never a draw)."""
    if run["status"] != "finished":
        return None
    if run.get("winner") not in (1, 2):
        return "draw"
    if run.get("tiebreak") == "lord_health" or run.get("reason") == "lord health":
        return "lord_health"
    return "lord_dead" if run.get("reason") == "lord dead" else "other"


def _cost(runs):
    return sum(float((r.get("cost") or {}).get("actual_cost") or 0) for r in runs)


def _round(value, places=4):
    return None if value is None else round(value, places)


def _game(run):
    return {"run": run["id"], "match_id": run["match_id"], "p1": run["players"]["p1"], "p2": run["players"]["p2"],
            "scenario": run["scenario"], "seed": run["seed"], "status": run["status"], "outcome": outcome(run),
            "winner": run.get("winner") if run["status"] == "finished" else None, "reason": run.get("reason"),
            "slices": run.get("slices"), "requests": run.get("requests"),
            "cost": _round(float((run.get("cost") or {}).get("actual_cost") or 0)), "log_sha256": run["log"]["sha256"]}


def pairs(runs):
    """[(unit_id, legs, rated, why)] per unit_id; rated only for two verified, finished, seat-swapped same-seed legs."""
    units = defaultdict(list)
    for r in runs:
        units[r.get("unit_id") or f"unpaired:{r['id']}"].append(r)
    out = []
    for unit, legs in sorted(units.items()):
        legs = sorted(legs, key=lambda r: r["match_id"])
        a, b = (legs + [None, None])[:2]
        if len(legs) != 2:
            why = "no partner leg" if len(legs) == 1 else f"{len(legs)} legs"
        elif not (a["players"]["p1"] == b["players"]["p2"] and a["players"]["p2"] == b["players"]["p1"]
                  and a["players"]["p1"] != a["players"]["p2"]):
            why = "seats not swapped"
        elif (a["seed"], a["scenario"]) != (b["seed"], b["scenario"]):
            why = "different seed or scenario"
        elif not all((r.get("verification") or {}).get("valid") is True for r in legs):
            why = "a leg's log did not verify"
        elif not all(r["status"] == "finished" for r in legs):
            why = "a leg did not finish (" + ", ".join(r["status"] for r in legs) + ")"
        else:
            why = None
        out.append((unit, legs, why is None, why))
    return out


def pair_result(legs):
    """Points per player over the two legs (win 1, draw 0.5) and a sentence."""
    points = Counter()
    for r in legs:
        p1, p2, w = r["players"]["p1"], r["players"]["p2"], r.get("winner")
        points[p1] += 1 if w == 1 else 0.5 if w is None else 0
        points[p2] += 1 if w == 2 else 0.5 if w is None else 0
    a, b = sorted(points)
    if points[a] == points[b]:
        text = f"split {points[a]:g}-{points[b]:g}"
    else:
        win, lose = (a, b) if points[a] > points[b] else (b, a)
        text = f"{win} won both legs" if points[win] == 2 else f"{win} {points[win]:g}-{points[lose]:g}"
    return dict(points), text


def _tally(games):
    counts = Counter(g["status"] for g in games)
    results = Counter(outcome(g) for g in games if g["status"] == "finished")
    return {"started": len(games), **{s: counts[s] for s in STATUSES}, "outcomes": {o: results[o] for o in OUTCOMES}}


def arena(runs, resamples=2000):
    by_cohort = defaultdict(list)
    for r in runs:
        by_cohort[r["cohort"]].append(r)
    cohorts = []
    for cohort, games in sorted(by_cohort.items()):
        units = pairs(games)
        rated = [(u, legs) for u, legs, ok, _ in units if ok]
        rows = [{"match_id": r["match_id"], "p1": r["players"]["p1"], "p2": r["players"]["p2"], "winner": r.get("winner"),
                 "unit_id": u} for u, legs in rated for r in legs]
        players = sorted({p for r in games for p in r["players"].values()})
        table = {}
        for p in players:
            mine = [r for r in games if p in r["players"].values()]
            seat = lambda r: 1 if r["players"]["p1"] == p else 2  # noqa: E731
            done = [r for r in mine if r["status"] == "finished"]
            table[p] = {**_tally(mine), "wins": sum(r.get("winner") == seat(r) for r in done),
                        "losses": sum(r.get("winner") == 3 - seat(r) for r in done),
                        "draws": sum(r.get("winner") not in (1, 2) for r in done),
                        "rated_games": sum(p in (x["p1"], x["p2"]) for x in rows)}
        ratings, anchor = None, None
        if rows:
            anchor = sorted({x["p1"] for x in rows} | {x["p2"] for x in rows})[0]
            fit = rate(rows, anchor=anchor, resamples=resamples)
            ratings = {p: {k: _round(v, 1) if isinstance(v, float) else v for k, v in s.items()} for p, s in fit["players"].items()}
        rated_players = sorted({x["p1"] for x in rows} | {x["p2"] for x in rows})
        signs = [{"a": a, "b": b, **paired_sign_test(rows, a, b)} for i, a in enumerate(rated_players) for b in rated_players[i + 1:]
                 if any({x["p1"], x["p2"]} == {a, b} for x in rows)]
        total = _cost(games)
        finished = sum(r["status"] == "finished" for r in games)
        cohorts.append({
            "cohort": cohort, "scenarios": sorted({r["scenario"] for r in games}), "seeds": sorted({r["seed"] for r in games}),
            "games": _tally(games), "players": table,
            "pairs": {"total": len(units), "rated": len(rated),
                      "list": [{"unit_id": u, "rated": ok, "why_not_rated": why, "legs": [r["id"] for r in legs],
                                "result": pair_result(legs)[1] if ok else None} for u, legs, ok, why in units]},
            "rating": {"method": "paired Bradley-Terry (eval.ratings.rate), 95% percentile bootstrap over rated pairs",
                       "resamples": resamples, "anchor": anchor, "anchor_rating": 1000, "players": ratings},
            "sign_tests": signs,
            "efficiency": {"cost_total": _round(total), "cost_basis": sorted({(r.get("cost") or {}).get("source") or "unknown" for r in games}),
                           "cost_per_finished_game": _round(total / finished) if finished else None,
                           "cost_per_rated_pair": _round(total / len(rated)) if rated else None,
                           "requests": sum(r.get("requests") or 0 for r in games)},
            "games_list": [_game(r) for r in sorted(games, key=lambda r: r["match_id"])],
        })
    return cohorts


def campaign(runs):
    by = defaultdict(list)
    for r in runs:
        by[r["cohort"]].append(r)
    cohorts = []
    for cohort, games in sorted(by.items()):
        rows = defaultdict(list)
        for r in games:
            llm = "p1" if str(r["players"]["p1"]).startswith("llm:") else "p2"
            lord = r["scenario"].split("-")[1] if r["scenario"].startswith("cpu-") else r["scenario"]
            rows[(r["players"][llm], lord)].append((r, 1 if llm == "p1" else 2))
        table = []
        for (model, lord), items in sorted(rows.items()):
            done = [(r, s) for r, s in items if r["status"] == "finished"]
            table.append({"model": model, "lord": lord, "seeds": sorted({r["seed"] for r, _ in items}),
                          **_tally([r for r, _ in items]),
                          "wins": sum(r.get("winner") == s for r, s in done), "losses": sum(r.get("winner") == 3 - s for r, s in done),
                          "draws": sum(r.get("winner") not in (1, 2) for r, _ in done),
                          "cost_total": _round(_cost([r for r, _ in items])), "runs": [r["id"] for r, _ in items]})
        total, finished = _cost(games), sum(r["status"] == "finished" for r in games)
        cohorts.append({"cohort": cohort, "games": _tally(games), "rows": table,
                        "efficiency": {"cost_total": _round(total), "cost_per_finished_game": _round(total / finished) if finished else None,
                                       "cost_basis": sorted({(r.get("cost") or {}).get("source") or "unknown" for r in games}),
                                       "requests": sum(r.get("requests") or 0 for r in games)},
                        "games_list": [_game(r) for r in sorted(games, key=lambda r: r["match_id"])]})
    return cohorts


def legacy(pilot, elo=None):
    """The pilot as published: per-model record from pilot.json (unchanged), its original Elo if given, never re-rated."""
    record = defaultdict(Counter)
    for m in pilot.get("matches", []):
        for seat in (1, 2):
            p = m[f"p{seat}"]
            record[p]["games"] += 1
            if m.get("status") != "finished":
                record[p]["unfinished"] += 1
            else:
                record[p]["wins" if m.get("winner") == seat else "losses" if m.get("winner") == 3 - seat else "draws"] += 1
    return {"label": LEGACY_LABEL, "suite": pilot.get("suite"), "matches": len(pilot.get("matches", [])),
            "players": {p: {k: c[k] for k in ("games", "wins", "losses", "draws", "unfinished")} for p, c in sorted(record.items())},
            "original_elo": elo, "usage": pilot.get("usage")}


_PATHISH = re.compile(r"(^/|/Users/|/root/|/home/|/var/|/tmp/|[A-Za-z]:\\)")
_FORBIDDEN_KEYS = {"path", "mac", "key", "log_key", "transcript", "messages", "prompt", "host"}


def sanitize_check(value, where="results"):
    """Raise if anything that must stay private would leave: path-like strings, MACs, keys, transcripts or hosts."""
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k).lower() in _FORBIDDEN_KEYS:
                raise ValueError(f"{where}.{k}: private field")
            sanitize_check(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            sanitize_check(v, f"{where}[{i}]")
    elif isinstance(value, str) and _PATHISH.search(value):
        raise ValueError(f"{where}: path-like value")


def build(manifest, pilot=None, elo=None, resamples=2000):
    runs = [r for r in manifest["runs"] if r.get("in_results")]
    bad = [r["id"] for r in runs if r["status"] not in STATUSES or r["track"] not in ("arena", "campaign")]
    if bad:
        raise ValueError(f"runs with an unknown status or track: {bad}")
    results = {"format": 1,
               "arena": arena([r for r in runs if r["track"] == "arena"], resamples),
               "campaign": campaign([r for r in runs if r["track"] == "campaign"]),
               "legacy_pilot": legacy(pilot, elo) if pilot is not None else None,
               "verification": sorted({(r.get("verification") or {}).get("method") or "unknown" for r in runs}),
               "notes": ["Arena rates only verified paired same-seed seat swaps where both legs finished.",
                         "Timeouts are wall-clock cutoffs: never draws, never rated.",
                         "Cost counts every started game, finished or not."]}
    sanitize_check(results)
    return results


def _money(x):
    return "—" if x is None else f"${x:,.2f}"


def summary(results):
    lines = ["# Stronghold Bench v1 results", ""]
    lines += ["## Arena (LLM vs LLM)", "", "Rated: verified paired same-seed seat swaps with both legs finished. "
              "Ratings are Bradley–Terry Elo with 95% bootstrap intervals over pairs, anchored at 1000 per cohort.", ""]
    for c in results["arena"]:
        g = c["games"]
        lines += [f"### {c['cohort']}", "",
                  f"{g['started']} started · {g['finished']} finished · {g['timeout']} wall-clock timeouts · "
                  f"{g['error']} technical failures · {g['stopped']} budget stops · "
                  f"{c['pairs']['rated']} of {c['pairs']['total']} pairs rated · scenarios {', '.join(c['scenarios'])} · seeds {c['seeds']}", "",
                  "| Model | Rating (95% CI) | Rated games | W (all finished) | L | D | Timeouts | Failures |", "|---|---|---|---|---|---|---|---|"]
        ratings = c["rating"]["players"] or {}
        for p, s in sorted(c["players"].items(), key=lambda kv: -(ratings.get(kv[0], {}).get("rating") or -1e9)):
            r = ratings.get(p)
            rating = ("1000 (anchor)" if p == c["rating"]["anchor"] else f"{r['rating']:.0f} ({r['low']:.0f}–{r['high']:.0f})") \
                if r and s["rated_games"] else "not rated"
            lines.append(f"| {p} | {rating} | {s['rated_games']} | {s['wins']} | {s['losses']} | {s['draws']} | {s['timeout']} | {s['error']} |")
        lines += ["", "Pairs: " + "; ".join(f"{', '.join(x['legs'])}: {x['result'] or 'not rated (' + x['why_not_rated'] + ')'}"
                                            for x in c["pairs"]["list"]), ""]
        if c["sign_tests"]:
            lines += ["Sign tests: " + "; ".join(f"{s['a']} vs {s['b']}: +{s['positive']} −{s['negative']} ={s['ties']}, p = {s['p_value']:.3g}"
                                                 for s in c["sign_tests"]), ""]
        e = c["efficiency"]
        lines += [f"Cost: {_money(e['cost_total'])} total · {_money(e['cost_per_finished_game'])} per finished game · "
                  f"{_money(e['cost_per_rated_pair'])} per rated pair · {e['requests']} requests. Basis: {'; '.join(e['cost_basis'])}.", ""]
    lines += ["## Campaign (LLM vs CPU lords)", ""]
    for c in results["campaign"]:
        g = c["games"]
        lines += [f"### {c['cohort']}", "", f"{g['started']} started · {g['finished']} finished · {g['timeout']} timeouts · {g['error']} technical failures", "",
                  "| Model | Lord | Seeds | W | D | L | Lord dead | Lord-health tiebreak | Timeouts | Failures | Cost |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in c["rows"]:
            lines.append(f"| {r['model']} | {r['lord']} | {r['seeds']} | {r['wins']} | {r['draws']} | {r['losses']} | "
                         f"{r['outcomes']['lord_dead']} | {r['outcomes']['lord_health']} | {r['timeout']} | {r['error']} | {_money(r['cost_total'])} |")
        e = c["efficiency"]
        lines += ["", f"Cost: {_money(e['cost_total'])} total · {_money(e['cost_per_finished_game'])} per finished game. Basis: {'; '.join(e['cost_basis'])}.", ""]
    leg = results.get("legacy_pilot")
    if leg:
        lines += [f"## {leg['label']}", "", f"`{leg['suite']}`, {leg['matches']} matches, shown as published; not re-rated.", "",
                  "| Model | Original Elo | W | L | Unfinished |", "|---|---|---|---|---|"]
        elo = (leg.get("original_elo") or {}).get("ratings", {})
        for p, s in sorted(leg["players"].items(), key=lambda kv: -(elo.get(kv[0]) or 0)):
            lines.append(f"| {p} | {elo.get(p, '—')} | {s['wins']} | {s['losses']} | {s['unfinished']} |")
        if leg.get("original_elo"):
            lines += ["", f"Original Elo source: {leg['original_elo'].get('source')}."]
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("manifest")
    parser.add_argument("-o", "--output", required=True, help="private directory for results.json and summary.md")
    parser.add_argument("--pilot", help="site/data/pilot.json (shown unchanged as the legacy pilot)")
    parser.add_argument("--legacy-elo", help='JSON {"ratings": {player: elo}, "source": text}: the pilot\'s published Elo')
    parser.add_argument("--resamples", type=int, default=2000)
    args = parser.parse_args(argv)
    manifest = json.loads(Path(args.manifest).read_text())
    pilot = json.loads(Path(args.pilot).read_text()) if args.pilot else None
    elo = json.loads(Path(args.legacy_elo).read_text()) if args.legacy_elo else None
    results = build(manifest, pilot, elo, args.resamples)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, allow_nan=False) + "\n")
    (out / "summary.md").write_text(summary(results))
    rated = sum(c["pairs"]["rated"] for c in results["arena"])
    print(f"arena: {len(results['arena'])} cohorts, {rated} rated pairs; campaign: {len(results['campaign'])} cohorts -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
