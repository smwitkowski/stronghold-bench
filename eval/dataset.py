"""A Hugging Face-ready dataset of saved, verified Stronghold Bench runs, and a fail-closed validator for it.

  python -m eval.dataset build MANIFEST --logs LOGS_DIR -o OUT_DIR [--replays PUBLIC_REPLAYS_DIR]
  python -m eval.dataset validate OUT_DIR

build reads the same private manifest as eval.results (only runs with in_results true, typed by results._project_run)
and each run's signed log from LOGS_DIR/<run.dir>/<run.log.file>, which must match the manifest's SHA-256 and pass the
keyless checks (eval.replay.unauthenticated). It writes:

  matches.jsonl   one row per run: players, scenario, seed, status and outcome, pair, cost and its basis, pins, counts
  orders.jsonl    one row per order the referee accepted at submission, from the signed inputs (typed arguments only:
                  schema-declared numbers, enum strings, and id lists as counts; read-only commands left out)
  skills.jsonl    Skills track rows (empty until those runs land; SKILLS_ROW is the schema)
  replays/        public replay projections (eval.replay_viewer's _public_replay), each *.replay.jsonl
  README.md       the dataset card, generated from the rows
  SHA256SUMS      every other file's SHA-256

validate fails closed. Every file must be listed in SHA256SUMS with a matching hash and nothing else may be present;
only .jsonl, .md and SHA256SUMS files are allowed and every one must be UTF-8 text (game files, saves, executables,
images, video and archives are refused by name and by content). Every row must match its file's schema exactly (fixed
keys and scalar types at every location); replays must already be in public form. All text is checked for emails,
long hex strings (keys, MACs, tokens) outside digest fields, paths and control characters.
"""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from bridge.commands import SPECS

from .replay import _READ_ONLY_CMDS, unauthenticated
from .replay_viewer import REFUSAL_LABELS, _public_replay, legacy_input_seq, public_args, refusal, write_replay
from .results import (BOOL, COST_BASIS_LABELS, INT, LABEL, NUM, OUTCOMES, REASONS, RUN, SHA, STATUSES, _Enum, _Opt,
                      _project_run, check_text, conform, outcome, pairs)
from .verify import read_log

FORMAT = 1
LICENSE = "CC BY 4.0 (proposed; Stephen to confirm)"
# Each approved cost-basis label (eval.results) has a short public code.
COST_BASIS = dict(zip(COST_BASIS_LABELS, ("provider-reported", "token-estimate", "charge-upper-bound")))
COST_BASIS_TEXT = {
    "provider-reported": "provider-reported cost per request (price-table estimate where the provider gave none)",
    "token-estimate": "token-price estimate for self-hosted vLLM; the real cost was GPU time, billed per app, not per match",
    "charge-upper-bound": "an upper bound: max(uncached price estimate, provider cost) per request; the provider billed "
                          "$8.27 for the whole 4-game cohort, which the logs do not split per match",
}
REFUSALS = tuple(sorted(set(REFUSAL_LABELS)))
_IMAGE_TAG = re.compile(r"crusader-base:[A-Za-z0-9._-]{1,40}")
_IMAGE_ID = re.compile(r"(?:sha256:|build )([0-9a-f]{12})")
_UCP3 = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}-[0-9a-f]{40}")
_MODULE = re.compile(r"[0-9a-f]{64}(?::[0-9a-f]{64})*")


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
MATCH_ROW = {
    "format": _Enum(FORMAT), "match_id": LABEL, "run": RUN, "cohort": LABEL, "track": _Enum("arena", "campaign"),
    "p1": LABEL, "p2": LABEL, "scenario": LABEL, "seed": INT, "unit_id": _Opt(LABEL),
    "status": _Enum(*STATUSES), "outcome": _Opt(_Enum(*OUTCOMES)), "winner": _Opt(_Enum(1, 2)),
    "reason": _Opt(_Enum(*REASONS[1:])), "slices": _Opt(INT), "last_tick": _Opt(INT), "requests": _Opt(INT),
    "pair_rated": BOOL, "pair_partner": _Opt(LABEL), "pair_why_not_rated": _Opt(_Enum(
        "no partner leg", "seats not swapped", "different seed or scenario", "a leg's log did not verify",
        *(f"a leg did not finish ({a}, {b})" for a in STATUSES for b in STATUSES), *(f"{n} legs" for n in range(3, 10)))),
    "cost": _Opt(NUM), "cost_basis": _Opt(_Enum(*COST_BASIS.values())),
    "verification": _Enum("unauthenticated", "authenticated"), "log_sha256": SHA,
    "exe_sha256": SHA, "module_sha256": _module, "save_sha256": SHA, "scenario_sha256": SHA, "ucp3_version": _Opt(_ucp3),
    "image_tag": _Opt(LABEL), "image_id": _Opt(_image_id),
    "orders_accepted_p1": INT, "orders_accepted_p2": INT, "orders_refused_p1": _COUNTS, "orders_refused_p2": _COUNTS,
}
ORDER_ROW = {"format": _Enum(FORMAT), "match_id": LABEL, "slice": INT, "player": _Enum(1, 2), "seq": INT,
             "cmd": _Enum(*SPECS), "exec_ok": _Opt(BOOL)}  # args: checked by _orders_arg
SKILLS_ROW = {"format": _Enum(FORMAT), "challenge": LABEL, "category": LABEL, "variant": _Enum("public", "heldout"),
              "seed": INT, "policy": LABEL, "status": _Enum("finished", "unfinished", "error"),
              "failure_class": _Opt(LABEL), "value": _Opt(NUM), "passed": BOOL, "score": NUM, "agent_slices": INT,
              "wall_seconds": NUM, "cost": _Opt(NUM), "requests": _Opt(INT), "log_sha256": _Opt(SHA)}
FILES = {"matches.jsonl": MATCH_ROW, "orders.jsonl": ORDER_ROW, "skills.jsonl": SKILLS_ROW}
ALLOWED_SUFFIXES = (".jsonl", ".md")
# Never in a dataset, whatever the name says: licensed game files, saves, executables, keys, media and archives.
REFUSED = re.compile(r"\.(exe|dll|sav|map|bik|wav|mp3|ogg|tgx|gm1|ani|cur|bin|dat|iso|key|pem|png|jpe?g|gif|webp|mp4|"
                     r"webm|zip|gz|tgz|7z|rar|tar|parquet|pkl|npy)$", re.IGNORECASE)
_MAGIC = (b"MZ", b"PK\x03\x04", b"\x89PNG", b"RIFF", b"ID3", b"\x1f\x8b", b"7z\xbc\xaf", b"Rar!", b"\x7fELF", b"PAR1",
          b"GIF8", b"\xff\xd8\xff", b"\x00\x00\x00")


def _orders_arg(cmd, key, value, where):
    """An order argument is a schema-declared field holding an int, number or label (the projection's own types)."""
    if key not in SPECS[cmd].get("properties", {}):
        raise ValueError(f"{where}: {key!r} is not a {cmd} argument")
    if not (type(value) is int or (isinstance(value, float) and value == value) or isinstance(value, str)):
        raise ValueError(f"{where}: unexpected {type(value).__name__}")
    if isinstance(value, str):
        _check_label_like(value, where)


def _check_label_like(value, where):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,60}", value):
        raise ValueError(f"{where}: expected a short label")
    check_text(value, where)


def check_row(name, row, where):
    """Raise unless `row` matches its file's schema exactly."""
    conform({k: v for k, v in row.items() if k != "args"} if name == "orders.jsonl" else row, FILES[name], where)
    if name == "orders.jsonl":
        if not isinstance(row.get("args"), dict):
            raise ValueError(f"{where}.args: expected an object")
        for k, v in row["args"].items():
            _orders_arg(row["cmd"], k, v, f"{where}.args.{k}")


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
    return (tag.group(0) if tag else None), (ident.group(1) if ident else None)


def build(manifest, logs, out, replays=None):
    logs, out = Path(logs), Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    raw = [r for r in manifest["runs"] if r.get("in_results") is True]
    runs = [_project_run(r) for r in raw]
    seen = Counter((r["cohort"], r["match_id"]) for r in runs)
    if any(n > 1 for n in seen.values()):
        raise ValueError("duplicate match IDs within a cohort")
    partner = {}
    for _, legs, ok, why in pairs(runs):
        for r in legs:
            other = [x for x in legs if x is not r]
            partner[r["id"]] = (ok, other[0]["match_id"] if len(other) == 1 else None, why)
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
            all_orders.append({"format": FORMAT, "match_id": run["match_id"], **{k: v for k, v in o.items() if k != "format"}})
        ok, other, why = partner[run["id"]]
        tag, ident = _image(source.get("image"))
        slices = [e for e in entries if e.get("kind") == "slice"]
        matches.append({
            "format": FORMAT, "match_id": run["match_id"], "run": run["id"], "cohort": run["cohort"], "track": run["track"],
            "p1": run["players"]["p1"], "p2": run["players"]["p2"], "scenario": run["scenario"], "seed": run["seed"],
            "unit_id": run["unit_id"], "status": run["status"], "outcome": outcome(run),
            "winner": run["winner"] if run["status"] == "finished" else None, "reason": run["reason"],
            "slices": len(slices), "last_tick": slices[-1].get("tick") if slices else None, "requests": run["requests"],
            "pair_rated": ok, "pair_partner": other, "pair_why_not_rated": why,
            "cost": run["cost"]["actual_cost"], "cost_basis": COST_BASIS.get(run["cost"]["source"]),
            "verification": "unauthenticated", "log_sha256": run["log"]["sha256"],
            **{k: start.get(k) for k in ("exe_sha256", "module_sha256", "save_sha256", "scenario_sha256", "ucp3_version")},
            "image_tag": tag, "image_id": ident,
            "orders_accepted_p1": sum(o["player"] == 1 for o in accepted),
            "orders_accepted_p2": sum(o["player"] == 2 for o in accepted),
            "orders_refused_p1": dict(sorted(refused[1].items())), "orders_refused_p2": dict(sorted(refused[2].items()))})
    for name, rows in (("matches.jsonl", matches), ("orders.jsonl", all_orders)):
        for i, row in enumerate(rows):
            check_row(name, row, f"{name}:{i + 1}")
    projected = {}
    for src in sorted(Path(replays).glob("*.replay.jsonl")) if replays else []:
        stem = src.name.removesuffix(".replay.jsonl")
        projected[stem] = _public_replay(read_log(src), stem)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("matches.jsonl", matches), ("orders.jsonl", all_orders), ("skills.jsonl", [])):
        (out / name).write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    if projected:
        (out / "replays").mkdir()
        for stem, rows in projected.items():
            write_replay(rows, out / "replays" / f"{stem}.replay.jsonl")
    (out / "README.md").write_text(card(matches, all_orders, sorted(projected)))
    write_sums(out)
    return {"matches": len(matches), "orders": len(all_orders), "skills": 0, "replays": len(projected)}


def write_sums(out):
    files = sorted(p for p in Path(out).rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    (Path(out) / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(out).as_posix()}\n" for p in files))


def _table(rows, head):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(str, r)) + " |" for r in rows)]


def card(matches, all_orders, replays):
    """The dataset card (README.md with Hugging Face front matter), generated from the rows."""
    by = Counter((m["track"], m["status"]) for m in matches)
    cohorts = Counter((m["cohort"], m["track"]) for m in matches)
    basis = Counter(m["cost_basis"] for m in matches)
    lines = ["---", "license: cc-by-4.0", "pretty_name: Stronghold Bench v1 matches", "configs:",
             "- config_name: matches", "  data_files: matches.jsonl", "- config_name: orders", "  data_files: orders.jsonl",
             "- config_name: skills", "  data_files: skills.jsonl", "---", "",
             "# Stronghold Bench v1: matches, orders and replays", "",
             f"License: {LICENSE}. The licence covers these records only. No game files, saves, executables, keys, "
             "transcripts or prompts are included; replays are positions and counts read from the game, not game assets.", "",
             "## Contents", "",
             *_table([("matches.jsonl", len(matches), "one row per started game"),
                      ("orders.jsonl", len(all_orders), "orders the referee accepted at submission, from the signed inputs"),
                      ("skills.jsonl", 0, "Skills track rows (schema below; no rows yet)"),
                      ("replays/", len(replays), "public replay projections: " + (", ".join(replays) or "none"))],
                     ("File", "Rows", "What")), "",
             "## Games by track and status", "",
             *_table(sorted((t, s, n) for (t, s), n in by.items()), ("Track", "Status", "Games")), "",
             "## Cohorts", "", "Each cohort ran its own code revision, prompt and models; compare within a cohort.", "",
             *_table(sorted((c, t, n) for (c, t), n in cohorts.items()), ("Cohort", "Track", "Games")), "",
             "## Fields", "",
             "**matches.jsonl.** `status` is finished, timeout (the run's wall-clock cap, never a draw), stopped (budget) "
             "or error (technical failure). `outcome` is set only for finished games: lord_dead, lord_health (the "
             "tick-cap tiebreak on lord health), draw or other. `pair_rated` is true only for a same-seed seat swap whose "
             "two legs both finished and verified; `pair_partner` names the other leg. `cost` is in USD; read it with "
             "`cost_basis`:", "",
             *(f"- `{code}` ({basis[code]} games): {COST_BASIS_TEXT[code]}." for code in COST_BASIS_TEXT), "",
             "`orders_accepted_p*` and `orders_refused_p*` count each seat's orders by the referee's answer at "
             "submission (refusal categories, never the error text). `exe_sha256`, `module_sha256`, `save_sha256`, "
             "`scenario_sha256` and `ucp3_version` are the start record's pins; `image_tag`/`image_id` name the bridge "
             "image where it is known.", "",
             "**orders.jsonl.** One row per accepted order: `match_id`, `slice`, `player` (seat 1 or 2), `seq` (the "
             "signed log's record number), `cmd` and `args`. Arguments keep only the command's schema-declared fields "
             "with number or enum values; a list of unit ids becomes its length. Read-only commands (state, events, "
             "look, find_sites, ...) and end_turn are left out. `exec_ok` is the in-game result where the log links it, "
             "else null (bench-v2 logs do not link in-game results to their orders).", "",
             "**skills.jsonl.** Empty in this release. Each row will hold `challenge`, `category`, `variant` (public or "
             "heldout), `seed`, `policy`, `status`, `failure_class`, `value`, `passed`, `score`, `agent_slices`, "
             "`wall_seconds`, `cost`, `requests` and `log_sha256`.", "",
             "**replays/.** `python -m eval.replay_viewer render FILE -o page.html` draws one; `page.html#s=N` opens it "
             "at slice N. Units, buildings, crews and walls were read from the game's memory while the original log was "
             "replayed with the same inputs; the replayed log matched the original's pins, every slice fingerprint and "
             "the outcome.", "",
             "## Verification and limits", "",
             "- Every log here was signed with a throwaway key that was not kept, so its MACs cannot be checked. What was "
             "checked: the hash chain links, start pins, record shapes, slice sequence and MAC shape "
             "(`eval.replay.unauthenticated`). Treat the records as unauthenticated.",
             "- Seed 1 only, one or two games per pairing: no result here supports a causal or significance claim on its own.",
             "- Timeouts are wall-clock cutoffs of the harness, not game outcomes.",
             "- Players are model labels as the runs recorded them; seat 1 and seat 2 start from mirrored positions.", "",
             "## Integrity", "", "`SHA256SUMS` lists every other file. `python -m eval.dataset validate DIR` re-checks "
             "the hashes, the file types and every row's schema.", ""]
    return "\n".join(lines)


def _is_text(data):
    if any(data.startswith(m) for m in _MAGIC):
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"\x00" not in data


def validate(directory):
    """Raise ValueError on the first problem; return row counts when the directory is a clean dataset."""
    directory = Path(directory)
    sums = directory / "SHA256SUMS"
    if not sums.is_file() or sums.is_symlink():
        raise ValueError("SHA256SUMS missing")
    listed = {}
    for line in sums.read_text().splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9._/-]+)", line)
        if not m or ".." in m.group(2).split("/"):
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
    counts = {}
    for name, path in sorted(present.items()):
        if REFUSED.search(name) or not name.endswith(ALLOWED_SUFFIXES):
            raise ValueError(f"{name}: file type not allowed in a dataset")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != listed[name]:
            raise ValueError(f"{name}: SHA-256 does not match SHA256SUMS")
        if not _is_text(data):
            raise ValueError(f"{name}: not UTF-8 text (a game file or other binary?)")
        text = data.decode()
        if name.endswith(".md"):
            check_text(text, name)
            continue
        rows = []
        for i, line in enumerate(text.splitlines(), 1):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                raise ValueError(f"{name}:{i}: not JSON") from None
        if name in FILES:
            for i, row in enumerate(rows, 1):
                if not isinstance(row, dict):
                    raise ValueError(f"{name}:{i}: expected an object")
                check_row(name, row, f"{name}:{i}")
        elif re.fullmatch(r"replays/[A-Za-z0-9._-]+\.replay\.jsonl", name):
            stem = name.removeprefix("replays/").removesuffix(".replay.jsonl")
            if json.loads(json.dumps(_public_replay(rows, stem))) != rows:
                raise ValueError(f"{name}: not a public replay projection")
            _scan(rows, name)
        else:
            raise ValueError(f"{name}: unexpected file")
        counts[name] = len(rows)
    for name in FILES:
        if name not in counts:
            raise ValueError(f"{name} missing")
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
