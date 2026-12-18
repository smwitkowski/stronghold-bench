"""A Hugging Face-ready dataset of saved, verified Stronghold Bench runs, and a fail-closed validator for it.

  python -m eval.dataset build MANIFEST --logs LOGS_DIR -o OUT_DIR [--replays PUBLIC_REPLAYS_DIR]
  python -m eval.dataset validate OUT_DIR

build reads the same private manifest as eval.results (only runs with in_results true, typed by results._project_run)
and each run's signed log from LOGS_DIR/<run.dir>/<run.log.file>, which must match the manifest's SHA-256 and pass the
keyless checks (eval.replay.unauthenticated). It writes:

  matches.jsonl   one row per run (key: `run`): players, scenario, seed, status, failure class and outcome, pair
                  (within its cohort, as eval.results pairs them), cost and its basis, tokens, revision, pins, counts
  orders.jsonl    one row per order the referee accepted at submission, from the signed inputs, keyed by `run`
                  (typed arguments only: schema-declared numbers in range, enum strings, and id lists as counts)
  skills.jsonl    Skills track rows (empty until those runs land; SKILLS_ROW is the schema)
  replays/        public replay projections (eval.replay_viewer's _public_replay), each *.replay.jsonl
  README.md       the dataset card, generated from the rows
  SHA256SUMS      every other file's SHA-256

validate fails closed. Every file must be listed in SHA256SUMS with a matching hash and nothing else may be present:
the three tables, README.md and replays/<stem>.replay.jsonl only, all UTF-8 text. JSON is parsed strictly (no duplicate
keys, no NaN or Infinity). Every row must match its file's schema exactly: fixed keys, scalar types, enums, ranges and
identifier patterns (players are `cpu`, `llm:<provider>/<model>` or `repl:<provider>/<model>`, match and unit ids are derived from the players,
scenario and seed). Orders must join to their match (run, match id, per-seat counts), pair flags must equal a
re-pairing of the rows within each cohort, replays must already be in public form, and README.md must be byte-equal
to the card generated from the rows. All text is checked for emails, long hex strings outside digest fields, paths
and control characters.
"""
import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

from bridge.commands import SPECS

from .replay import _READ_ONLY_CMDS, unauthenticated
from .replay_viewer import (REFUSAL_LABELS, _public_replay, id_count_ok, legacy_input_seq, public_args, refusal,
                            write_replay)
from .results import (BOOL, COST_BASIS_LABELS, INT, LABEL, NUM, OUTCOMES, REASONS, RUN, SHA, STATUSES, _Enum, _Opt,
                      _project_run, check_text, conform, outcome, pairs)
from .verify import read_log

FORMAT = 1
LICENSE = "CC BY 4.0"
LICENSE_NAME = "proposed-cc-by-4.0-pending-approval"  # the card's metadata: no licence is declared final until approved
# Each approved cost-basis label (eval.results) has a short public code.
COST_BASIS = dict(zip(COST_BASIS_LABELS, ("provider-reported", "token-estimate", "charge-upper-bound")))
COST_BASIS_TEXT = {
    "provider-reported": "provider-reported cost per request (price-table estimate where the provider gave none)",
    "token-estimate": "token-price estimate for self-hosted vLLM; the real cost was GPU time, billed per app, not per match",
    "charge-upper-bound": "an upper bound: max(uncached price estimate, provider cost) per request; the provider billed "
                          "$8.27 for the whole 4-game cohort, which the logs do not split per match",
}
REFUSALS = tuple(sorted(set(REFUSAL_LABELS)))
IMAGE_TAGS = ("crusader-base:bench-v2", "crusader-base:rl-v2")  # the only bridge image tags a dataset may name
_IMAGE_TAG = re.compile(r"crusader-base:[A-Za-z0-9._-]{1,40}")
_IMAGE_ID = re.compile(r"(?:sha256:|build )([0-9a-f]{12})")
_UCP3 = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}-[0-9a-f]{40}")
_MODULE = re.compile(r"[0-9a-f]{64}(?::[0-9a-f]{64})*")
_PLAYER = re.compile(r"cpu|(?:llm|repl):[A-Za-z0-9][A-Za-z0-9-]{0,39}/[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
_HOSTISH = re.compile(r"[A-Za-z][A-Za-z0-9-]*(?:\.[A-Za-z][A-Za-z0-9-]*){2,}")  # a.b.c: a hostname, not a model name
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")  # cohorts, scenarios, replay stems
_REVISION = re.compile(r"[0-9a-f]{40}")
FAILURE_CLASSES = ("wall_clock", "budget", "api_timeout", "context_length", "other_error")
STATUS_FAILURES = {"finished": (None,), "timeout": ("wall_clock",), "stopped": ("budget",),
                   "error": ("api_timeout", "context_length", "other_error")}
WHY_NOT_RATED = ("no partner leg", "seats not swapped", "different seed or scenario", "a leg's log did not verify",
                 *(f"a leg did not finish ({a}, {b})" for a in STATUSES for b in STATUSES),
                 *(f"{n} legs" for n in range(3, 10)))


def _ucp3(v, where):
    if not (isinstance(v, str) and _UCP3.fullmatch(v)):
        raise ValueError(f"{where}: expected a UCP3 version with its commit")


def _module(v, where):
    if not (isinstance(v, str) and _MODULE.fullmatch(v)):
        raise ValueError(f"{where}: expected module SHA-256s")


def _image_id(v, where):
    if not (isinstance(v, str) and re.fullmatch(r"[0-9a-f]{12}", v)):
        raise ValueError(f"{where}: expected a 12-character image id")


def _COUNTS(v, where):
    """Refusal category -> count."""
    if not isinstance(v, dict) or any(k not in REFUSALS or type(n) is not int or n < 0 for k, n in v.items()):
        raise ValueError(f"{where}: expected refusal category counts")


def _player(v, where):
    if not (isinstance(v, str) and _PLAYER.fullmatch(v)) or _HOSTISH.search(v):
        raise ValueError(f"{where}: expected cpu or llm:<provider>/<model> or repl:<provider>/<model>")
    check_text(v, where)


def _name(v, where):
    if not (isinstance(v, str) and _NAME.fullmatch(v)):
        raise ValueError(f"{where}: expected a lowercase name")
    check_text(v, where)


def _revision(v, where):
    if not (isinstance(v, str) and _REVISION.fullmatch(v)):
        raise ValueError(f"{where}: expected a 40-character git revision")


def _count(v, where):
    if type(v) is not int or v < 0:
        raise ValueError(f"{where}: expected a non-negative integer")


def _money(v, where):
    if not (type(v) in (int, float) and math.isfinite(v) and v >= 0):
        raise ValueError(f"{where}: expected a finite non-negative number")


MATCH_ROW = {
    "format": _Enum(FORMAT), "run": RUN, "match_id": LABEL, "cohort": _name, "track": _Enum("arena", "campaign"),
    "p1": _player, "p2": _player, "scenario": _name, "seed": _count, "unit_id": _Opt(LABEL),
    "status": _Enum(*STATUSES), "failure_class": _Opt(_Enum(*FAILURE_CLASSES)), "outcome": _Opt(_Enum(*OUTCOMES)),
    "winner": _Opt(_Enum(1, 2)), "reason": _Opt(_Enum(*REASONS[1:])), "slices": _count, "last_tick": _Opt(_count),
    "requests": _Opt(_count), "tokens_cached": _Opt(_count), "tokens_total": _Opt(_count),
    "pair_rated": BOOL, "pair_partner": _Opt(RUN), "pair_why_not_rated": _Opt(_Enum(*WHY_NOT_RATED)),
    "cost": _Opt(_money), "cost_basis": _Opt(_Enum(*COST_BASIS.values())),
    "verification": _Enum("unauthenticated", "authenticated"), "log_sha256": SHA, "revision": _Opt(_revision),
    "exe_sha256": SHA, "module_sha256": _module, "save_sha256": SHA, "scenario_sha256": SHA, "ucp3_version": _Opt(_ucp3),
    "image_tag": _Opt(_Enum(*IMAGE_TAGS)), "image_id": _Opt(_image_id),
    "orders_accepted_p1": _count, "orders_accepted_p2": _count, "orders_refused_p1": _COUNTS, "orders_refused_p2": _COUNTS,
}
ORDER_ROW = {"format": _Enum(FORMAT), "run": RUN, "match_id": LABEL, "slice": _count, "player": _Enum(1, 2),
             "seq": _count, "cmd": _Enum(*SPECS), "exec_ok": _Opt(BOOL)}  # args: checked by _orders_arg
SKILLS_ROW = {"format": _Enum(FORMAT), "challenge": LABEL, "category": LABEL, "variant": _Enum("public", "heldout"),
              "seed": _count, "policy": LABEL, "status": _Enum("finished", "unfinished", "error"),
              "failure_class": _Opt(_Enum(*FAILURE_CLASSES)), "value": _Opt(NUM), "passed": BOOL, "score": NUM,
              "agent_slices": _count, "wall_seconds": _money, "cost": _Opt(_money), "requests": _Opt(_count),
              "log_sha256": _Opt(SHA)}
FILES = {"matches.jsonl": MATCH_ROW, "orders.jsonl": ORDER_ROW, "skills.jsonl": SKILLS_ROW}
CARD = "README.md"
_REPLAY_FILE = re.compile(r"replays/([a-z0-9][a-z0-9-]{0,79})\.replay\.jsonl")
# Never in a dataset, whatever the name says: licensed game files, saves, executables, keys, media and archives.
REFUSED = re.compile(r"\.(exe|dll|sav|map|bik|wav|mp3|ogg|tgx|gm1|ani|cur|bin|dat|iso|key|pem|png|jpe?g|gif|webp|mp4|"
                     r"webm|zip|gz|tgz|7z|rar|tar|parquet|pkl|npy)$", re.IGNORECASE)
_MAGIC = (b"MZ", b"PK\x03\x04", b"\x89PNG", b"RIFF", b"ID3", b"\x1f\x8b", b"7z\xbc\xaf", b"Rar!", b"\x7fELF", b"PAR1",
          b"GIF8", b"\xff\xd8\xff", b"\x00\x00\x00")


def _orders_arg(cmd, key, value, where):
    """An order argument as public_args writes it: a field the command's schema declares, holding one of its enum
    strings, an integer inside its declared range, a finite number where the schema allows one, or for an id list its
    length (see replay_viewer.id_count_ok). Booleans, objects and lists are never published."""
    spec = SPECS[cmd].get("properties", {}).get(key)
    if spec is None:
        raise ValueError(f"{where}: {key!r} is not a {cmd} argument")
    types = spec.get("type") if isinstance(spec.get("type"), list) else [spec.get("type")]
    if isinstance(value, str):
        if value not in (spec.get("enum") or ()):
            raise ValueError(f"{where}: not one of the schema's values")
        return
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{where}: expected a finite number or an enum string")
    if "integer" in types or "number" in types:
        if type(value) is float and "number" not in types:
            raise ValueError(f"{where}: expected an integer")
        if value < spec.get("minimum", -math.inf) or value > spec.get("maximum", math.inf):
            raise ValueError(f"{where}: outside the schema's range")
    elif "array" in types:
        if not id_count_ok(spec, value):
            raise ValueError(f"{where}: expected an id-list length within the schema's item limits")
    else:
        raise ValueError(f"{where}: the schema has no number here")


def check_row(name, row, where):
    """Raise unless `row` matches its file's schema exactly."""
    conform({k: v for k, v in row.items() if k != "args"} if name == "orders.jsonl" else row, FILES[name], where)
    if name == "orders.jsonl":
        if not isinstance(row.get("args"), dict):
            raise ValueError(f"{where}.args: expected an object")
        for k, v in row["args"].items():
            _orders_arg(row["cmd"], k, v, f"{where}.args.{k}")
    if name == "matches.jsonl":
        _check_match(row, where)


def _side(player, scenario):
    return scenario if player == "cpu" else quote(player, safe="")


def _check_match(row, where):
    """Cross-field rules: ids derived from players, scenario and seed; failure class and outcome follow the status."""
    p1, p2, scenario, seed = row["p1"], row["p2"], row["scenario"], row["seed"]
    units = [f"{_side(a, scenario)}-vs-{_side(b, scenario)}-s{seed}" for a, b in ((p1, p2), (p2, p1))]
    if not any(re.fullmatch(re.escape(u) + r"(?:-[0-9]{1,3})?", row["match_id"]) and row["unit_id"] in (None, u)
               for u in units):
        raise ValueError(f"{where}: match_id/unit_id are not derived from the players, scenario and seed")
    if row["failure_class"] not in STATUS_FAILURES[row["status"]]:
        raise ValueError(f"{where}: failure_class does not match status")
    if (row["status"] == "finished") != (row["outcome"] is not None) or (row["winner"] is not None and row["status"] != "finished"):
        raise ValueError(f"{where}: outcome and winner are for finished games only")
    if row["track"] == "arena" and "cpu" in (p1, p2) or row["track"] == "campaign" and "cpu" not in (p1, p2):
        raise ValueError(f"{where}: track does not match the players")


def orders(entries):
    """(accepted rows, refused Counter per seat) from a signed log's inputs. An order is accepted when the referee's
    submission for it says ok: linked by input_seq, or for bench-v2 logs by being the record right after its input.
    exec_ok is the in-game result when the log links it (input_seq), else None."""
    previous, linked, submitted, executed = None, {}, {}, {}
    for e in entries:
        if e.get("kind") in ("submission", "command"):
            seq = e["input_seq"] if "input_seq" in e else legacy_input_seq(e, previous)
            if seq is not None:
                (submitted if e["kind"] == "submission" else executed)[seq] = e
        previous = e
    rows, refused = [], {1: Counter(), 2: Counter()}
    for e in entries:
        cmd, player = e.get("cmd"), e.get("player")
        if e.get("kind") != "input" or cmd in _READ_ONLY_CMDS or cmd == "end_turn" or player not in (1, 2):
            continue
        sub = submitted.get(e.get("seq"))
        if sub is None or cmd not in SPECS:
            continue  # unanswered or unknown: not an accepted order
        if sub.get("ok") is not True:
            refused[player][refusal(sub)] += 1
            continue
        run = executed.get(e["seq"])
        rows.append({"format": FORMAT, "slice": e["slice"], "player": player, "seq": e["seq"], "cmd": cmd,
                     "args": public_args(cmd, e.get("args")),
                     "exec_ok": run.get("ok") if run is not None and isinstance(run.get("ok"), bool) else None})
    return rows, refused


def _image(text):
    if not isinstance(text, str):
        return None, None
    tag, ident = _IMAGE_TAG.search(text), _IMAGE_ID.search(text)
    tag = tag.group(0) if tag else None
    if tag is not None and tag not in IMAGE_TAGS:
        raise ValueError(f"image tag {tag!r} is not an approved public tag")
    return tag, (ident.group(1) if ident else None)


def build(manifest, logs, out, replays=None):
    logs, out = Path(logs), Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    raw = [r for r in manifest["runs"] if r.get("in_results") is True]
    runs = [_project_run(r) for r in raw]
    if len({r["id"] for r in runs}) != len(runs):
        raise ValueError("duplicate run ids")
    seen = Counter((r["cohort"], r["match_id"]) for r in runs)
    if any(n > 1 for n in seen.values()):
        raise ValueError("duplicate match IDs within a cohort")
    matches, all_orders = [], []
    for source, run in zip(raw, runs):
        path = logs / source["dir"] / source["log"]["file"]
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != run["log"]["sha256"]:
            raise ValueError(f"{run['id']}: log does not match the manifest's SHA-256")
        entries = [json.loads(line) for line in data.decode().splitlines() if line.strip()]
        audit = unauthenticated(entries)
        if not audit["valid"]:
            raise ValueError(f"{run['id']}: log fails the keyless checks: {audit['errors'][:3]}")
        start = entries[0]
        accepted, refused = orders(entries)
        for o in accepted:
            all_orders.append({"format": FORMAT, "run": run["id"], "match_id": run["match_id"],
                               **{k: v for k, v in o.items() if k != "format"}})
        tag, ident = _image(source.get("image"))
        slices = [e for e in entries if e.get("kind") == "slice"]
        matches.append({
            "format": FORMAT, "run": run["id"], "match_id": run["match_id"], "cohort": run["cohort"], "track": run["track"],
            "p1": run["players"]["p1"], "p2": run["players"]["p2"], "scenario": run["scenario"], "seed": run["seed"],
            "unit_id": run["unit_id"], "status": run["status"], "failure_class": source.get("failure_class"),
            "outcome": outcome(run), "winner": run["winner"] if run["status"] == "finished" else None,
            "reason": run["reason"], "slices": len(slices), "last_tick": slices[-1].get("tick") if slices else None,
            "requests": run["requests"], "tokens_cached": source.get("cached_tokens"), "tokens_total": None,
            "pair_rated": False, "pair_partner": None, "pair_why_not_rated": None,  # set below, within the cohort
            "cost": run["cost"]["actual_cost"], "cost_basis": COST_BASIS.get(run["cost"]["source"]),
            "verification": "unauthenticated", "log_sha256": run["log"]["sha256"], "revision": source.get("revision"),
            **{k: start.get(k) for k in ("exe_sha256", "module_sha256", "save_sha256", "scenario_sha256", "ucp3_version")},
            "image_tag": tag, "image_id": ident,
            "orders_accepted_p1": sum(o["player"] == 1 for o in accepted),
            "orders_accepted_p2": sum(o["player"] == 2 for o in accepted),
            "orders_refused_p1": dict(sorted(refused[1].items())), "orders_refused_p2": dict(sorted(refused[2].items()))})
    flags = pair_flags(matches)
    for m in matches:
        m["pair_rated"], m["pair_partner"], m["pair_why_not_rated"] = flags[m["run"]]
    for name, rows in (("matches.jsonl", matches), ("orders.jsonl", all_orders)):
        for i, row in enumerate(rows):
            check_row(name, row, f"{name}:{i + 1}")
    _check_join(matches, all_orders)
    projected = {}
    for src in sorted(Path(replays).glob("*.replay.jsonl")) if replays else []:
        stem = src.name.removesuffix(".replay.jsonl")
        if not _REPLAY_FILE.fullmatch(f"replays/{src.name}"):
            raise ValueError(f"{src.name}: replay names are lowercase letters, digits and hyphens")
        projected[stem] = _public_replay(read_log(src), stem)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("matches.jsonl", matches), ("orders.jsonl", all_orders), ("skills.jsonl", [])):
        (out / name).write_text("".join(json.dumps(r, sort_keys=True, allow_nan=False) + "\n" for r in rows))
    if projected:
        (out / "replays").mkdir()
        for stem, rows in projected.items():
            write_replay(rows, out / "replays" / f"{stem}.replay.jsonl")
    (out / "README.md").write_text(card(matches, all_orders, sorted(projected)))
    write_sums(out)
    return {"matches": len(matches), "orders": len(all_orders), "skills": 0, "replays": len(projected)}


def pair_flags(matches):
    """run -> (rated, partner run, why not rated), pairing like eval.results: by unit id within each cohort. Every
    exported log passed the keyless checks, so each leg counts as verified here."""
    cohorts = defaultdict(list)
    for m in matches:
        cohorts[m["cohort"]].append({"id": m["run"], "match_id": m["match_id"], "unit_id": m["unit_id"], "seed": m["seed"],
                                     "scenario": m["scenario"], "status": m["status"],
                                     "players": {"p1": m["p1"], "p2": m["p2"]}, "verification": {"valid": True}})
    flags = {}
    for _, runs in sorted(cohorts.items()):
        for _, legs, ok, why in pairs(runs):
            for r in legs:
                other = [x["id"] for x in legs if x is not r]
                flags[r["id"]] = (ok, other[0] if len(other) == 1 else None, why)
    return flags


def _check_join(matches, all_orders):
    """Orders join to exactly one match by run, carry its match id, and add up to its per-seat counts; pair flags are
    the cohort-local pairing of the rows."""
    by_run = {m["run"]: m for m in matches}
    if len(by_run) != len(matches):
        raise ValueError("matches.jsonl: duplicate run")
    flags = pair_flags(matches)
    for m in matches:
        if (m["pair_rated"], m["pair_partner"], m["pair_why_not_rated"]) != flags[m["run"]]:
            raise ValueError(f"matches.jsonl {m['run']}: pair flags differ from the cohort's pairing")
    seen, counts = set(), Counter()
    for i, o in enumerate(all_orders, 1):
        m = by_run.get(o["run"])
        if m is None or o["match_id"] != m["match_id"]:
            raise ValueError(f"orders.jsonl:{i}: no match with this run and match_id")
        if (o["run"], o["seq"]) in seen:
            raise ValueError(f"orders.jsonl:{i}: duplicate (run, seq)")
        seen.add((o["run"], o["seq"]))
        counts[o["run"], o["player"]] += 1
    for m in matches:
        if (counts[m["run"], 1], counts[m["run"], 2]) != (m["orders_accepted_p1"], m["orders_accepted_p2"]):
            raise ValueError(f"matches.jsonl {m['run']}: accepted-order counts differ from orders.jsonl")


def write_sums(out):
    files = sorted(p for p in Path(out).rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    (Path(out) / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(out).as_posix()}\n" for p in files))


def _table(rows, head):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(str, r)) + " |" for r in rows)]


def _span(values):
    lo, hi = min(values), max(values)
    return str(lo) if lo == hi else f"{lo}–{hi}"


def card(matches, all_orders, replays):
    """The dataset card (README.md with Hugging Face front matter), generated from the rows alone; validate regenerates
    it and requires README.md to be byte-equal."""
    by = Counter((m["track"], m["status"]) for m in matches)
    basis = Counter(m["cost_basis"] for m in matches)
    seeds = Counter(m["seed"] for m in matches)
    failures = Counter(m["failure_class"] for m in matches if m["failure_class"])
    cohort_rows, single, multi = [], [], []
    for cohort in sorted({m["cohort"] for m in matches}):
        games = [m for m in matches if m["cohort"] == cohort]
        per_pairing = Counter((m["scenario"], frozenset((m["p1"], m["p2"]))) for m in games)
        cohort_seeds = sorted({m["seed"] for m in games})
        cohort_rows.append((cohort, games[0]["track"], len(games), ", ".join(map(str, cohort_seeds)),
                            ", ".join(sorted({m["scenario"] for m in games})), _span(per_pairing.values()),
                            sum(m["pair_rated"] for m in games) // 2))
        (single if len(cohort_seeds) == 1 else multi).append(f"{cohort} ({_span(per_pairing.values())})")
    revised = sum(m["revision"] is not None for m in matches)
    cached = sum(m["tokens_cached"] is not None for m in matches)
    lines = ["---", "license: other", f"license_name: {LICENSE_NAME}", "pretty_name: Stronghold Bench v1 matches",
             "configs:", "- config_name: matches", "  data_files: matches.jsonl", "- config_name: orders",
             "  data_files: orders.jsonl", "- config_name: skills", "  data_files: skills.jsonl", "---", "",
             "# Stronghold Bench v1: matches, orders and replays", "",
             f"License: {LICENSE} proposed, pending approval. No licence granted. The metadata above says so "
             "(`license: other`). Once approved it will cover these records only. No game files, saves, "
             "executables, keys, transcripts or prompts are included; replays are positions and counts read from the "
             "game, not game assets.", "",
             "## Contents", "",
             *_table([("matches.jsonl", len(matches), "one row per started game, keyed by `run`"),
                      ("orders.jsonl", len(all_orders), "orders the referee accepted at submission, from the signed "
                                                        "inputs; join to matches on `run`"),
                      ("skills.jsonl", 0, "Skills track rows (schema below; no rows yet)"),
                      ("replays/", len(replays), "public replay projections: " + (", ".join(replays) or "none"))],
                     ("File", "Rows", "What")), "",
             "## Games by track and status", "",
             *_table(sorted((t, s, n) for (t, s), n in by.items()), ("Track", "Status", "Games")), "",
             "Unfinished games by failure class: " + (", ".join(f"{k} {n}" for k, n in sorted(failures.items())) or "none")
             + ".", "",
             "## Cohorts", "", "Each cohort ran its own code revision, prompt and models; compare within a cohort. "
             "Games per pairing counts every game between the same two players on the same scenario.", "",
             *_table(cohort_rows, ("Cohort", "Track", "Games", "Seeds", "Scenarios", "Games per pairing", "Rated pairs")), "",
             "Games by seed: " + ", ".join(f"seed {k}: {n}" for k, n in sorted(seeds.items())) + ".", "",
             "## Fields", "",
             "**matches.jsonl.** `run` is the row's unique key; `match_id` repeats across cohorts and reruns. `status` "
             "is finished, timeout (the run's wall-clock cap, never a draw), stopped (budget) or error (technical "
             "failure); `failure_class` says why an unfinished game stopped (wall_clock, budget, api_timeout, "
             "context_length, other_error). `outcome` is set only for finished games: lord_dead, lord_health (the "
             "tick-cap tiebreak on lord health), draw or other. Pairs are formed within a cohort: `pair_rated` is true "
             "only for a same-seed seat swap whose two legs both finished and verified, `pair_partner` is the other "
             "leg's `run`, and `pair_why_not_rated` says why not. `cost` is in USD; read it with `cost_basis`:", "",
             *(f"- `{code}` ({basis[code]} games): {COST_BASIS_TEXT[code]}." for code in COST_BASIS_TEXT), "",
             f"`tokens_cached` is the run's cached prompt tokens as its results recorded them ({cached} games; null "
             "where none was recorded). `tokens_total` is null throughout: these runs did not record total tokens per "
             "match, and cached tokens are not a total. `revision` is the bench commit the run's log directory "
             f"recorded ({revised} games; null = unknown, never guessed). `orders_accepted_p*` and `orders_refused_p*` "
             "count each seat's orders by the referee's answer at submission (refusal categories, never the error "
             "text; \"cannot afford\" covers any missing resource, such as gold, weapons or idle peasants). "
             "`exe_sha256`, `module_sha256`, `save_sha256`, `scenario_sha256` and `ucp3_version` are the start record's "
             "pins; `image_tag`/`image_id` name the bridge image where it is known.", "",
             "**orders.jsonl.** One row per accepted order: `run` and `match_id` (its match), `slice`, `player` (seat 1 "
             "or 2), `seq` (the signed log's record number), `cmd` and `args`. Arguments keep only the command's "
             "schema-declared fields with in-range numbers or enum values; a list of unit ids becomes its length. "
             "Read-only commands (state, events, look, find_sites, ...) and end_turn are left out. `exec_ok` is the "
             "in-game result where the log links it, else null (bench-v2 logs do not link in-game results to their "
             "orders).", "",
             "**skills.jsonl.** Empty in this release. Each row will hold `challenge`, `category`, `variant` (public or "
             "heldout), `seed`, `policy`, `status`, `failure_class`, `value`, `passed`, `score`, `agent_slices`, "
             "`wall_seconds`, `cost`, `requests` and `log_sha256`.", "",
             "**replays/.** `python -m eval.replay_viewer render FILE -o page.html` draws one; `page.html#s=N` opens it "
             "at slice N. Units, buildings, crews and walls were read from the game's memory while the original log was "
             "replayed with the same inputs; the replayed log matched the original's pins, every slice fingerprint and "
             "the outcome (REPLAY-SAME, unauthenticated original: see below).", "",
             "## Verification and limits", "",
             "- Every log here was signed with a throwaway key that was not kept, so its MACs cannot be checked. What was "
             "checked: the hash chain links, start pins, record shapes, slice sequence and MAC shape "
             "(`eval.replay.unauthenticated`). Treat the records as unauthenticated.",
             "- One seed only: " + (", ".join(single) or "none") + ". Several seeds: " + (", ".join(multi) or "none")
             + ". (Games per pairing in brackets.) No result here supports a causal or significance claim on its own.",
             "- Timeouts are wall-clock cutoffs of the harness, not game outcomes.",
             "- Players are model labels as the runs recorded them. Rated Arena pairs swap model seats on the same "
             "scenario and seed. Campaign uses a fixed CPU opponent. Starting locations and build sites can differ "
             "between seats.", "",
             "## Integrity", "", "`SHA256SUMS` lists every other file. `python -m eval.dataset validate DIR` re-checks "
             "the hashes, the file names and types, every row's schema, the orders-to-matches join and the pairing, and "
             "that this card is the one the rows generate.", ""]
    return "\n".join(lines)


def _is_text(data):
    if any(data.startswith(m) for m in _MAGIC):
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"\x00" not in data


def _unique(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError(f"duplicate key {sorted(k for k in set(keys) if keys.count(k) > 1)}")
    return dict(pairs)


def _no_constant(name):
    raise ValueError(f"non-finite number {name}")


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        _no_constant(text)
    return value


def loads(line):
    """Strict JSON: duplicate keys, NaN, Infinity and overflowing numbers (1e999) are errors, not silently resolved."""
    return json.loads(line, object_pairs_hook=_unique, parse_constant=_no_constant, parse_float=_finite)


def validate(directory):
    """Raise ValueError on the first problem; return row counts when the directory is a clean dataset."""
    directory = Path(directory)
    sums = directory / "SHA256SUMS"
    if not sums.is_file() or sums.is_symlink():
        raise ValueError("SHA256SUMS missing")
    listed = {}
    for line in sums.read_text().splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9._/-]+)", line)
        if not m or ".." in m.group(2).split("/") or m.group(2) in listed:
            raise ValueError(f"SHA256SUMS: malformed line {line!r}")
        listed[m.group(2)] = m.group(1)
    present = {}
    for p in directory.rglob("*"):
        if p.is_symlink():
            raise ValueError(f"{p.relative_to(directory)}: links are not allowed")
        if p.is_file() and p != sums:
            present[p.relative_to(directory).as_posix()] = p
    if set(present) != set(listed):
        raise ValueError(f"files and SHA256SUMS differ: unlisted {sorted(set(present) - set(listed))}, "
                         f"missing {sorted(set(listed) - set(present))}")
    for name in (*FILES, CARD):
        if name not in present:
            raise ValueError(f"{name} missing")
    counts, tables, replays, card_text = {}, {}, [], None
    for name, path in sorted(present.items()):
        replay = _REPLAY_FILE.fullmatch(name)
        if name not in FILES and name != CARD and not replay or REFUSED.search(name):
            raise ValueError(f"{name}: unexpected file (only the tables, {CARD} and replays/<name>.replay.jsonl)")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != listed[name]:
            raise ValueError(f"{name}: SHA-256 does not match SHA256SUMS")
        if not _is_text(data):
            raise ValueError(f"{name}: not UTF-8 text (a game file or other binary?)")
        text = data.decode()
        if name == CARD:
            card_text = text
            continue
        rows = []
        for i, line in enumerate(text.splitlines(), 1):
            try:
                rows.append(loads(line))
            except ValueError as exc:
                raise ValueError(f"{name}:{i}: not strict JSON ({exc})") from None
        if name in FILES:
            for i, row in enumerate(rows, 1):
                if not isinstance(row, dict):
                    raise ValueError(f"{name}:{i}: expected an object")
                check_row(name, row, f"{name}:{i}")
            tables[name] = rows
        else:
            stem = replay.group(1)
            check_text(stem, name)
            if json.loads(json.dumps(_public_replay(rows, stem))) != rows:
                raise ValueError(f"{name}: not a public replay projection")
            _scan(rows, name)
            replays.append(stem)
        counts[name] = len(rows)
    _check_join(tables["matches.jsonl"], tables["orders.jsonl"])
    if card_text != card(tables["matches.jsonl"], tables["orders.jsonl"], sorted(replays)):
        raise ValueError(f"{CARD}: not the card these rows generate (only the generated card may ship)")
    return counts


_GRIDS = ("terrain", "elevation")


def _scan(value, where, key=None):
    """Text checks on a replay (its structure is checked by _public_replay); map grid rows are checked there by charset."""
    if isinstance(value, dict):
        for k, v in value.items():
            check_text(str(k), f"{where} key")
            _scan(v, f"{where}.{k}", k)
    elif isinstance(value, list):
        if key in _GRIDS:
            return
        for v in value:
            _scan(v, where, key)
    elif isinstance(value, str):
        check_text(value, where)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="build a dataset directory from a private manifest and its logs")
    b.add_argument("manifest")
    b.add_argument("--logs", required=True, help="directory holding <run.dir>/<run.log.file> for every run")
    b.add_argument("-o", "--output", required=True, help="a new or empty directory")
    b.add_argument("--replays", help="directory of public *.replay.jsonl projections (eval.replay_viewer build)")
    v = sub.add_parser("validate", help="check a dataset directory; exits 1 on any problem")
    v.add_argument("directory")
    args = parser.parse_args(argv)
    if args.command == "build":
        counts = build(json.loads(Path(args.manifest).read_text()), args.logs, args.output, args.replays)
        validate(args.output)
        print("built and validated:", ", ".join(f"{k} {n}" for k, n in counts.items()), "->", args.output)
        return 0
    try:
        counts = validate(args.directory)
    except ValueError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print("VALID:", ", ".join(f"{k} {n}" for k, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
