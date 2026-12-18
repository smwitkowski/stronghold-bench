"""Arena, Campaign and efficiency results from a private manifest of saved, verified runs.

  python -m eval.results MANIFEST -o OUT_DIR [--pilot site/data/pilot.json] [--legacy-elo ELO.json]
      -> OUT_DIR/results.json (sanitized) and OUT_DIR/summary.md

MANIFEST is {"runs": [...]}; each run has id, cohort, track (arena | campaign), in_results, players {p1, p2},
scenario, seed, unit_id, status (finished | timeout | stopped | error), winner, reason, tiebreak, slices, requests,
cost {actual_cost, source}, verification {valid, method} and log {sha256}. Only runs with in_results true are used,
and only those fields are read, typed (_project_run): players must be exactly p1 and p2, and cost.source,
verification.method and the legacy Elo's method/source must equal an approved public label (COST_BASIS_LABELS,
VERIFICATION_LABELS, ELO_TEXT_LABELS), or the build stops.

Arena rates only verified paired same-seed seat swaps where both legs finished (a unit_id with exactly two legs, seats
swapped): paired Bradley-Terry (eval.ratings, bootstrap over pairs) and exact sign tests. Unpaired finishes, timeouts,
budget stops and technical failures are counted, never rated, and a timeout is never a draw. Each cohort is rated on
its own: cohorts ran different revisions and prompts. Campaign is per lord. Cost is the runs' recorded actual_cost,
unfinished games included, so they count against efficiency. The output must match RESULTS_SCHEMA exactly (conform):
fixed keys and scalar types at every location, a long hex string only as a game log's SHA-256; summary.md is rendered
from that checked object. Neither file is written on failure.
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
# Approved public labels. Free text from a manifest, pilot or Elo file is never copied: each such field must equal one
# of these, or the build stops. Add a label here (reviewed) to publish a new kind of cost basis or verification.
COST_BASIS_LABELS = (
    "results.jsonl actual_cost: provider-reported usage.cost per request (price-table estimate where the provider gave none)",
    "results.jsonl actual_cost: token-price estimate for self-hosted Modal vLLM; real cost is Modal GPU time (billed per "
    "app, not per match)",
    "results.jsonl actual_cost: PR #9 usage charge = max(uncached price estimate, provider cost), an upper bound; "
    "OpenRouter billed $8.27 for the whole cohort (usage.jsonl provider_cost, 1,175 requests), which the log does not "
    "split per match",
)
VERIFICATION_LABELS = ("unauthenticated (eval.replay.unauthenticated)", "authenticated (eval.verify)")
ELO_TEXT_LABELS = (
    "Bradley-Terry Elo over the seven games that ended in a lord's death; the five timeouts carry no score (as published)",
    "practicemodelabs.com /stronghold-bench/ preliminary leaderboard (org repo public/stronghold-bench/index.html at "
    "7709aec31419)",
)
_RUN_ID = re.compile(r"run-[0-9]{1,6}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
TIEBREAKS = (None, "lord_health")
PILOT_STATUSES = ("finished", "unfinished")


def _int(v, where, optional=False):
    if (v is None and optional) or (type(v) is int and v >= 0):
        return v
    raise ValueError(f"{where}: expected a non-negative integer")


def _label(v, where, optional=False):
    if v is None and optional:
        return v
    if not (isinstance(v, str) and _LABEL.fullmatch(v)):
        raise ValueError(f"{where}: expected a label")
    check_text(v, where)
    return v


def _one_of(v, allowed, where):
    if v not in allowed or type(v) not in {type(a) for a in allowed}:
        raise ValueError(f"{where}: {v!r} is not an approved value")
    return v


def _project_run(run):
    """The fields results use, typed; nothing else from a manifest run is read."""
    where = f"run {run.get('id')!r}"
    players = run.get("players")
    if not isinstance(players, dict) or set(players) != {"p1", "p2"}:
        raise ValueError(f"{where}: players must be exactly p1 and p2")
    cost, verification, log = (run.get(k) if isinstance(run.get(k), dict) else {} for k in ("cost", "verification", "log"))
    actual = cost.get("actual_cost")
    if not (actual is None or _number(actual)):
        raise ValueError(f"{where}: actual_cost must be a number")
    source = cost.get("source")
    if not (isinstance(log.get("sha256"), str) and _SHA256.fullmatch(log["sha256"])):
        raise ValueError(f"{where}: log sha256 must be 64 lowercase hex characters")
    if not (isinstance(run.get("id"), str) and _RUN_ID.fullmatch(run["id"])):
        raise ValueError(f"{where}: run id must look like run-<n>")
    return {"scaffold": _one_of(run.get("scaffold"), (None, "react", "repl"), where + " scaffold"),
            "id": run["id"], "cohort": _label(run.get("cohort"), where + " cohort"),
            "track": _one_of(run.get("track"), ("arena", "campaign"), where + " track"),
            "match_id": _label(run.get("match_id"), where + " match_id"),
            "players": {p: _label(players[p], f"{where} {p}") for p in ("p1", "p2")},
            "scenario": _label(run.get("scenario"), where + " scenario"), "seed": _int(run.get("seed"), where + " seed"),
            "unit_id": _label(run.get("unit_id"), where + " unit_id", optional=True),
            "status": _one_of(run.get("status"), STATUSES, where + " status"),
            "winner": _one_of(run.get("winner"), (1, 2, None), where + " winner"),
            "reason": _one_of(run.get("reason"), REASONS, where + " reason"),
            "tiebreak": _one_of(run.get("tiebreak"), TIEBREAKS, where + " tiebreak"),
            "slices": _int(run.get("slices"), where + " slices", optional=True),
            "requests": _int(run.get("requests"), where + " requests", optional=True),
            "cost": {"actual_cost": actual,
                     "source": None if source is None else _one_of(source, COST_BASIS_LABELS, where + " cost source")},
            "verification": {"valid": verification.get("valid") is True,
                             "method": None if verification.get("method") is None else
                             _one_of(verification.get("method"), VERIFICATION_LABELS, where + " verification method")},
            "log": {"sha256": log["sha256"]}}


def _project_pilot(pilot):
    if not isinstance(pilot, dict) or not isinstance(pilot.get("matches"), list):
        raise ValueError("pilot: expected {suite, matches: [...], usage}")
    matches = []
    for i, m in enumerate(pilot["matches"]):
        if not isinstance(m, dict):
            raise ValueError(f"pilot match {i}: expected an object")
        matches.append({"p1": _label(m.get("p1"), f"pilot match {i} p1"), "p2": _label(m.get("p2"), f"pilot match {i} p2"),
                        "status": _one_of(m.get("status"), PILOT_STATUSES, f"pilot match {i} status"),
                        "winner": _one_of(m.get("winner"), (1, 2, None), f"pilot match {i} winner")})
    usage = pilot.get("usage")
    if usage is not None and not isinstance(usage, dict):
        raise ValueError("pilot usage: expected an object")
    for k, v in (usage or {}).items():
        if k not in USAGE_FIELDS or not _number(v):
            raise ValueError(f"pilot usage: unknown field or non-number {k!r}")
    return {"suite": _label(pilot.get("suite"), "pilot suite", optional=True), "matches": matches, "usage": usage}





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
        # Legacy manifests lack scaffold. Always check seat prefixes as well so
        # a mislabeled run or a mixed match cannot silently join a rating table.
        scaffolds = {r["scaffold"] for r in games if r.get("scaffold")}
        for game in games:
            for player in game["players"].values():
                if player.startswith("llm:"):
                    scaffolds.add("react")
                elif player.startswith("repl:"):
                    scaffolds.add("repl")
        if len(scaffolds) > 1:
            raise ValueError(f"{cohort}: cannot pool react and repl scaffolds in one Arena cohort")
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
            llm = "p1" if str(r["players"]["p1"]).startswith(("llm:", "repl:")) else "p2"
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
            "original_elo": _elo(elo, set(record)), "usage": _usage(pilot.get("usage"))}


USAGE_FIELDS = ("requests", "prompt_tokens", "cached_tokens", "completion_tokens", "usd")


def _number(v):
    return type(v) in (int, float) and v == v and abs(v) != float("inf")


def _usage(usage):
    """Only the pilot's usage counts, as numbers."""
    return None if usage is None else {k: v for k, v in usage.items() if k in USAGE_FIELDS and _number(v)}


def _elo(elo, players):
    """The published Elo as {ratings: {player: number}, method, source}; ratings only for the pilot's seated players."""
    if elo is None:
        return None
    if not isinstance(elo, dict) or not isinstance(elo.get("ratings"), dict):
        raise ValueError("legacy Elo: expected {ratings: {player: number}, method, source}")
    out = {}
    for k in elo:
        if k == "ratings":
            for p, v in elo[k].items():
                if p not in players or not _number(v):
                    raise ValueError(f"legacy Elo: rating for a player not seated in the pilot, or not a number: {p!r}")
            out[k] = {_label(p, "legacy Elo player"): v for p, v in elo[k].items()}
        elif k in ("method", "source"):
            out[k] = _one_of(elo[k], ELO_TEXT_LABELS, f"legacy Elo {k}")
    return out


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


# ---- the output schema: every location has fixed keys and scalar types; nothing else may be published.
class _Opt:
    def __init__(self, spec): self.spec = spec


class _Enum:
    def __init__(self, *values): self.values = values


class _Labels:
    """A mapping from player labels to `spec` (player tables, ratings)."""
    def __init__(self, spec): self.spec = spec


class _Partial:
    """A mapping whose keys are a subset of `spec`'s."""
    def __init__(self, spec): self.spec = spec


def _check_int(v, where):
    if type(v) is not int:
        raise ValueError(f"{where}: expected an integer")


def _check_num(v, where):
    if not _number(v):
        raise ValueError(f"{where}: expected a number")


def _check_bool(v, where):
    if type(v) is not bool:
        raise ValueError(f"{where}: expected true or false")


def _check_label(v, where):
    _label(v, where)


def _check_text(v, where):
    if not isinstance(v, str) or len(v) > 400 or "\n" in v:
        raise ValueError(f"{where}: expected one line of text")
    check_text(v, where)


def _check_sha(v, where):
    if not (isinstance(v, str) and _SHA256.fullmatch(v)):
        raise ValueError(f"{where}: expected a SHA-256")


def _check_run(v, where):
    if not (isinstance(v, str) and _RUN_ID.fullmatch(v)):
        raise ValueError(f"{where}: expected a run id")


INT, NUM, BOOL, LABEL, TEXT, SHA, RUN = _check_int, _check_num, _check_bool, _check_label, _check_text, _check_sha, _check_run
_OUTCOMES = {o: INT for o in OUTCOMES}
_TALLY = {"started": INT, **{s: INT for s in STATUSES}, "outcomes": _OUTCOMES}
_GAME = {"run": RUN, "match_id": LABEL, "p1": LABEL, "p2": LABEL, "scenario": LABEL, "seed": INT,
         "status": _Enum(*STATUSES), "outcome": _Opt(_Enum(*OUTCOMES)), "winner": _Opt(_Enum(1, 2)),
         "reason": _Opt(_Enum(*REASONS[1:])), "slices": _Opt(INT), "requests": _Opt(INT), "cost": NUM,
         "log_sha256": SHA}  # the only place a long hex string may appear
_RECORD = {"wins": INT, "losses": INT, "draws": INT}
_EFFICIENCY = {"cost_total": NUM, "cost_basis": [_Enum(*COST_BASIS_LABELS, "unknown")],
               "cost_per_finished_game": _Opt(NUM), "requests": INT}
_ARENA = {"cohort": LABEL, "scenarios": [LABEL], "seeds": [INT], "games": _TALLY,
          "players": _Labels({**_TALLY, **_RECORD, "rated_games": INT}),
          "pairs": {"total": INT, "rated": INT,
                    "list": [{"unit_id": LABEL, "rated": BOOL, "why_not_rated": _Opt(TEXT), "legs": [RUN],
                              "result": _Opt(TEXT)}]},
          "rating": {"method": TEXT, "resamples": INT, "anchor": _Opt(LABEL), "anchor_rating": INT,
                     "players": _Opt(_Labels({"rating": NUM, "low": NUM, "high": NUM, "games": INT, **_RECORD}))},
          "sign_tests": [{"a": LABEL, "b": LABEL, "positive": INT, "negative": INT, "ties": INT, "p_value": NUM}],
          "efficiency": {**_EFFICIENCY, "cost_per_rated_pair": _Opt(NUM)},
          "games_list": [_GAME]}
_CAMPAIGN = {"cohort": LABEL, "games": _TALLY,
             "rows": [{"model": LABEL, "lord": LABEL, "seeds": [INT], **_TALLY, **_RECORD, "cost_total": NUM,
                       "runs": [RUN]}],
             "efficiency": _EFFICIENCY, "games_list": [_GAME]}
_LEGACY = {"label": _Enum(LEGACY_LABEL), "suite": _Opt(LABEL), "matches": INT,
           "players": _Labels({"games": INT, **_RECORD, "unfinished": INT}),
           "original_elo": _Opt(_Partial({"ratings": _Labels(NUM), "method": _Enum(*ELO_TEXT_LABELS),
                                          "source": _Enum(*ELO_TEXT_LABELS)})),
           "usage": _Opt(_Partial({k: NUM for k in USAGE_FIELDS}))}
RESULTS_SCHEMA = {"format": _Enum(1), "arena": [_ARENA], "campaign": [_CAMPAIGN], "legacy_pilot": _Opt(_LEGACY),
                  "verification": [_Enum(*VERIFICATION_LABELS, "unknown")], "notes": [TEXT]}


def conform(value, spec=RESULTS_SCHEMA, where="results"):
    """Raise unless value matches spec exactly: known keys only, required keys present, the declared scalar type at
    every location (a list or mapping where a scalar belongs is rejected)."""
    if isinstance(spec, _Opt):
        if value is not None:
            conform(value, spec.spec, where)
    elif isinstance(spec, _Enum):
        if isinstance(value, (dict, list)) or value not in spec.values or type(value) not in {type(v) for v in spec.values}:
            raise ValueError(f"{where}: not an approved value")
    elif isinstance(spec, list):
        if not isinstance(value, list):
            raise ValueError(f"{where}: expected a list")
        for i, item in enumerate(value):
            conform(item, spec[0], f"{where}[{i}]")
    elif isinstance(spec, (dict, _Partial, _Labels)):
        if not isinstance(value, dict):
            raise ValueError(f"{where}: expected an object")
        if isinstance(spec, _Labels):
            for k, v in value.items():
                _label(k, f"{where} key")
                conform(v, spec.spec, f"{where}.{k}")
            return
        fields = spec.spec if isinstance(spec, _Partial) else spec
        unknown = [k for k in value if k not in fields]
        missing = [] if isinstance(spec, _Partial) else [k for k in fields if k not in value]
        if unknown or missing:
            raise ValueError(f"{where}: unknown fields {unknown} or missing fields {missing}")
        for k, v in value.items():
            conform(v, fields[k], f"{where}.{k}")
    else:
        spec(value, where)


def sanitize_check(results):
    """The published results must match RESULTS_SCHEMA (raises ValueError otherwise)."""
    conform(results)


def build(manifest, pilot=None, elo=None, resamples=2000):
    runs = [_project_run(r) for r in manifest["runs"] if r.get("in_results") is True]
    pilot = None if pilot is None else _project_pilot(pilot)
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
