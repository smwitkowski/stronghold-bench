"""Audit canonical referee HMAC-chained JSONL logs."""
import argparse
import hashlib
import hmac
import json
from collections import Counter
from itertools import zip_longest
from pathlib import Path


def _iter_log(path):
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def read_log(path):
    return list(_iter_log(path))


def _match_records(entries):
    """Collect structural records in log order, retaining duplicates for validation."""
    starts, slices, ends = [], [], []
    for entry in entries:
        kind = entry.get("kind")
        if kind == "start":
            starts.append(entry)
        elif kind == "slice":
            slices.append(entry)
        elif kind == "match_end":
            ends.append(entry)
    return starts, slices, ends


def verify(entries, key):
    """Return an audit summary; a valid prefix cannot prove log completeness."""
    if isinstance(entries, (str, Path)):
        entries = read_log(entries)
    if isinstance(key, str):
        key = key.encode()
    errors = []
    refusals = Counter()
    previous = ""
    for seq, entry in enumerate(entries):
        payload = dict(entry)
        mac = payload.pop("mac", None)
        if payload.get("seq") != seq or payload.get("prev") != previous or not isinstance(mac, str):
            errors.append(f"broken chain at entry {seq}")
        elif not hmac.compare_digest(mac, hmac.new(key, json.dumps(payload, sort_keys=True).encode(), hashlib.sha256).hexdigest()):
            errors.append(f"invalid MAC at entry {seq}")
        previous = mac
        if entry.get("kind") in ("submission", "command") and entry.get("ok") is False:
            refusals[(entry.get("stage"), entry.get("player"))] += 1

    starts, slices, ends = _match_records(entries)
    if len(starts) != 1 or not entries or entries[0].get("kind") != "start":
        errors.append("expected one initial start record")
    elif any(k not in starts[0] for k in ("scenario", "seed", "tick", "scenario_name", "scenario_sha256")):
        errors.append("start record missing pins")
    for i, entry in enumerate(slices):
        if entry.get("slice") != i or not entry.get("fingerprint") or any(k not in entry for k in ("tick", "match_over")):
            errors.append(f"invalid slice {i}")
    if len(ends) > 1 or (ends and entries[-1] is not ends[-1]):
        errors.append("inconsistent match_end")
    if ends and slices and ends[-1].get("outcome") != slices[-1].get("match_over"):
        # Execution errors produce match_end without a corresponding slice.
        if not (isinstance(ends[-1].get("outcome"), dict) and "error" in ends[-1]["outcome"] and slices[-1].get("match_over") is None):
            errors.append("inconsistent match_end")
    if slices and slices[-1].get("match_over") is not None and not ends:
        errors.append("terminal slice missing match_end")
    return {"valid": not errors, "errors": errors, "start": starts[0] if starts else None,
            "refusals": {stage: {seat: refusals[(stage, seat)] for seat in (1, 2) if refusals[(stage, seat)]} for stage in ("parse", "submit", "exec")},
            "slices": slices, "outcome": ends[-1].get("outcome") if ends else None}


def verify_file(path, key):
    return verify(path, key)["valid"]


def refusal_summary(entries):
    """Count refusals and noteworthy events without implying authentication."""
    refusals = Counter()
    events = Counter()
    for entry in entries:
        if entry.get("kind") in ("submission", "command") and entry.get("ok") is False:
            refusals[(entry.get("stage"), entry.get("player"), entry.get("cmd"), entry.get("error"))] += 1
        if entry.get("kind") == "event" and entry.get("type") in ("order_stalled", "trade_refused"):
            events[entry["type"]] += 1
    return {"refusals": [{"stage": stage, "player": player, "cmd": cmd, "error": error, "count": count}
                         for (stage, player, cmd, error), count in refusals.items()],
            "events": {name: events[name] for name in ("order_stalled", "trade_refused")}}


def _same_log(first, second):
    """Compare raw JSONL lines, including line endings and any trailing records."""
    with first.open("rb") as left, second.open("rb") as right:
        return all(a == b for a, b in zip_longest(left, right))


def _directory_entries(directory):
    # Only paths depend on results. Keep first-seen order without retaining payloads.
    missing = object()
    match_ids = dict.fromkeys(row.get("match_id", missing) for row in _iter_log(directory / "results.jsonl"))
    for match_id in match_ids:
        if match_id is missing:  # Fail at the same position as a full-row index.
            raise KeyError("match_id")
        normal = directory / (match_id + ".jsonl")
        error = directory / (match_id + ".error.jsonl")
        if normal.exists():
            yield from _iter_log(normal)
        if error.exists() and (not normal.exists() or not _same_log(error, normal)):
            yield from _iter_log(error)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Summarize unauthenticated referee refusals and events")
    parser.add_argument("path", type=Path, help="match JSONL or results directory")
    args = parser.parse_args(argv)
    entries = _directory_entries(args.path) if args.path.is_dir() else _iter_log(args.path)
    print(json.dumps(refusal_summary(entries), indent=2))


if __name__ == "__main__":
    main()
