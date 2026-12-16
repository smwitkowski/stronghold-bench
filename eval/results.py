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
unfinished games included, so they count against efficiency. The output is an allowlist projection checked fail-closed
(sanitize_check, check_text): no paths, emails, MACs, keys, tokens or transcripts; neither file is written on failure.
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


REASONS = (None, "lord dead", "lord health")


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


def _reason(run):
    if run.get("reason") not in REASONS:
        raise ValueError(f"{run['id']}: unknown reason (known: {REASONS})")
    return run.get("reason")


def _game(run):
    return {"run": run["id"], "match_id": run["match_id"], "p1": run["players"]["p1"], "p2": run["players"]["p2"],
            "scenario": run["scenario"], "seed": run["seed"], "status": run["status"], "outcome": outcome(run),
            "winner": run.get("winner") if run["status"] == "finished" else None, "reason": _reason(run),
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
            fitted = sum(s["games"] for s in fit["players"].values()) / 2
            if fitted != 2 * len(rated):
                raise ValueError(f"{cohort}: {len(rated)} rated pairs but {fitted:g} fitted games (expected 2 per pair)")
            ratings = {p: {k: _round(v, 1) if isinstance(v, float) else v for k, v in s.items()} for p, s in fit["players"].items()}
        rated_players = sorted({x["p1"] for x in rows} | {x["p2"] for x in rows})
        signs = [{"a": a, "b": b, **paired_sign_test(rows, a, b)} for i, a in enumerate(rated_players) for b in rated_players[i + 1:]
                 if any({x["p1"], x["p2"]} == {a, b} for x in rows)]
        if sum(t["positive"] + t["negative"] + t["ties"] for t in signs) != len(rated):
            raise ValueError(f"{cohort}: sign tests do not cover each rated pair exactly once")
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
            "original_elo": _elo(elo), "usage": _usage(pilot.get("usage"))}


USAGE_FIELDS = ("requests", "prompt_tokens", "cached_tokens", "completion_tokens", "usd")


def _number(v):
    return type(v) in (int, float) and v == v and abs(v) != float("inf")


def _usage(usage):
    """Only the pilot's usage counts, as numbers."""
    return None if usage is None else {k: v for k, v in usage.items() if k in USAGE_FIELDS and _number(v)}


def _elo(elo):
    """The published Elo as {ratings: {player: number}, method, source}; nothing else is copied."""
    if elo is None:
        return None
    out = {k: elo[k] for k in elo if k in ("ratings", "method", "source")}
    out["ratings"] = {p: v for p, v in (out.get("ratings") or {}).items() if _number(v)}
    return out


# Every key results.json may hold. Keys under "players" and "ratings" are player labels, checked as labels.
KEYS = frozenset("""a anchor anchor_rating arena b cached_tokens campaign cohort completion_tokens cost cost_basis
    cost_per_finished_game cost_per_rated_pair cost_total draw draws efficiency error finished format games games_list
    high label legacy_pilot legs list log_sha256 lord lord_dead lord_health losses low match_id matches method model
    negative notes original_elo other outcome outcomes p1 p2 p_value pairs players positive prompt_tokens rated
    rated_games rating ratings reason requests resamples result rows run runs scenario scenarios seed seeds sign_tests
    slices source started status stopped suite ties timeout total unfinished unit_id usage usd verification
    why_not_rated winner wins""".split())
LABEL_PARENTS = ("players", "ratings")
HASH_KEYS = ("log_sha256",)  # the only place a long hex string may appear: a log's SHA-256
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/%+-]{0,119}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_HEX = re.compile(r"[0-9a-fA-F]{32,}")
# An absolute path of two or more parts (a site path such as " /stronghold-bench/" is one part), a home or Windows path,
# a known system root anywhere, or a parent reference.
_PATHISH = re.compile(r"(?:^|[\s\"'(=,;\[])~?/[\w.-]+/[\w.-]|(?:^|[\s\"'(=,;\[])~/|"
                      r"/(?:Users|root|home|opt|var|tmp|private|etc|srv|mnt|proc)/|[A-Za-z]:\\|\.\./")


def check_text(text, where="text"):
    """Raise on anything private in public free text: emails, long hex strings (keys, MACs, tokens), paths."""
    if _EMAIL.search(text):
        raise ValueError(f"{where}: email address")
    if _HEX.search(text):
        raise ValueError(f"{where}: long hex string (key, MAC or token?)")
    if _PATHISH.search(text):
        raise ValueError(f"{where}: path-like value")
    if any(ord(c) < 32 and c != "\n" for c in text):
        raise ValueError(f"{where}: control character")


def sanitize_check(value, where="results", parent=None):
    """Fail closed: every key must be a known field (or a player label under players/ratings), every string passes
    check_text, and a long hex string is allowed only as a log SHA-256 under its own key."""
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(f"{where}: non-string key")
            if parent in LABEL_PARENTS:
                if not _LABEL.fullmatch(k):
                    raise ValueError(f"{where}: invalid player label {k!r}")
                check_text(k, f"{where} label")
            elif k not in KEYS:
                raise ValueError(f"{where}.{k}: unknown field")
            if k in HASH_KEYS and parent not in LABEL_PARENTS:
                if not (isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)):
                    raise ValueError(f"{where}.{k}: not a SHA-256")
                continue
            sanitize_check(v, f"{where}.{k}", k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            sanitize_check(v, f"{where}[{i}]", parent)
    elif isinstance(value, str):
        check_text(value, where)
    elif not (value is None or isinstance(value, bool) or _number(value)):
        raise ValueError(f"{where}: unexpected {type(value).__name__}")


def build(manifest, pilot=None, elo=None, resamples=2000):
    runs = [r for r in manifest["runs"] if r.get("in_results")]
    bad = [r["id"] for r in runs if r["status"] not in STATUSES or r["track"] not in ("arena", "campaign")]
    if bad:
        raise ValueError(f"runs with an unknown status or track: {bad}")
    # Before any count: eval.ratings keeps only the last row per match_id, so a duplicate would silently drop a leg.
    seen = Counter((r["cohort"], r["match_id"]) for r in runs)
    dupes = sorted(f"{c}/{m}" for (c, m), n in seen.items() if n > 1)
    if dupes:
        raise ValueError(f"duplicate match IDs within a cohort: {dupes}")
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
    results = build(manifest, pilot, elo, args.resamples)  # raises before anything is written
    text = summary(results)
    check_text(text, "summary.md")
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, allow_nan=False) + "\n")
    (out / "summary.md").write_text(text)
    rated = sum(c["pairs"]["rated"] for c in results["arena"])
    print(f"arena: {len(results['arena'])} cohorts, {rated} rated pairs; campaign: {len(results['campaign'])} cohorts -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
