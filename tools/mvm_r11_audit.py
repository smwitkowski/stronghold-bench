#!/usr/bin/env python3
"""Audit R11-style games offline.

Wall-building calls are exactly build_wall (including wall, stairs and
crenellations kinds). attack and attack_building are counted separately from
other attacks. Accepted/refused describe execution, not just queue submission;
unobserved outcomes are reported as pending. model_turns counts trace rows;
slices counts logged end_turn records for the seat. Signed logs are not verified here.
"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
import re
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from mvm_result_engine import decide
from mvm_r10_report import classify, read_jsonl

WALL = {"build_wall"}
ATTACK = {"attack", "attack_building"}
CAMERA = {"target is not a visible enemy unit", "target is not a visible enemy building", "give exactly one of target_id or building_id"}
# Variable portions of server/game refusal text are preserved in output.
KNOWN_PATTERNS = (
    r"stairs must start next to one of your walls; \(-?\d+,-?\d+\) is not",
    r"tile \(-?\d+,-?\d+\) (?:is not free(?:: .*)?|is taken by .*?)(?:; nothing was placed)?",
    r"\d+ tiles of (?:wall|low_wall|stairs|crenel) cost [\d.]+ stone; you have [\d.]+",
    r"\(-?\d+,-?\d+\) is off the map(?:; nothing was placed)?",
    r"unit \d+ is not one of your live soldiers; see state\(\)\['units'\] \(owner \d+\)",
    r"peace time: no attacks before tick \d+ \(\d+ ticks left\)",
    r"order cap exceeded \(\d+ for \d+ ticks\)",
    r"build_wall must stay entirely in your own half",
    r"the game did not place it(?:.*)?",
    r"target is not a visible enemy (?:unit|building)",
    r"give exactly one of target_id or building_id",
    r"x1, y1, x2, y2 must be integers",
    r"a wall runs straight: x1 == x2 or y1 == y2",
    r"a (?:wall|low_wall|stairs|crenel) line is at most \d+ tiles",
    r"kind must be one of \[.*\]",
)


def is_argument_parse_error(reason):
    return re.fullmatch(
        r'(?:Expecting value|Expecting property name enclosed in double quotes|'
        r"Expecting ':' delimiter|Expecting ',' delimiter|Extra data|"
        r'Unterminated string starting at|Invalid control character at|'
        r'Invalid \\escape|Invalid \\u[0-9A-Fa-f]{4} escape): line \d+ column \d+ \(char \d+\)',
        reason,
    ) is not None


def calls(row):
    """Yield each order and its immediate submission response, preserving batches."""
    pending = {}
    for msg in row.get("exchange", []):
        if msg.get("role") == "assistant":
            pending = {c["id"]: c["function"]["name"] for c in msg.get("tool_calls", [])}
            for name in pending.values():
                if name in WALL | ATTACK:
                    yield name, None
        elif msg.get("role") == "tool" and msg.get("tool_call_id") in pending:
            name = pending[msg["tool_call_id"]]
            if name in WALL | ATTACK:
                try:
                    response = json.loads(msg.get("content", ""))
                except (TypeError, ValueError):
                    continue
                if isinstance(response, dict) and "error" in response:
                    yield name, str(response["error"])


def empty_orders():
    return {"sent": 0, "accepted": 0, "refused": 0, "pending": 0, "reasons": {}}


def build_report(results, traces, telemetry, logs):
    telemetry, logs = Path(telemetry), Path(logs)
    by_match = defaultdict(list)
    for row in traces:
        by_match[row["match_id"]].append(row)
    records, seat_rows, wins, mismatches, unknown = [], defaultdict(list), defaultdict(Counter), [], Counter()
    for result in results:
        match = result["match_id"]
        with gzip.open(telemetry / (match + ".telemetry.json.gz"), "rt") as f:
            tel = json.load(f)
        logpath = logs / (match + ".jsonl") if logs.is_dir() else logs
        entries = read_jsonl(logpath)
        start = next(e for e in entries if e.get("kind") == "start")
        frames = tel["frames"]
        original = {p: next(u for u in frames[0][1] if u[1] == "lord" and u[2] == p) for p in (1, 2)}
        last = {p: next((u for u in frames[-1][1] if u[0] == original[p][0] and u[1] == "lord" and u[2] == p), None) for p in (1, 2)}
        hp = {p: last[p][5] if last[p] is not None else 0 for p in (1, 2)}
        try:
            computed = decide({p: hp[p] > 0 for p in (1, 2)}, frames[-1][0], start["tick_budget"], cap_rule="lord_health", health=hp, full_health={p: original[p][5] for p in (1, 2)})
        except ValueError:
            computed = None
        expected = {"winner": result.get("winner"), "reason": result.get("reason"), "tick": result["ticks"]}
        actual = {"winner": computed.get("winner") if computed else None, "reason": computed.get("reason") if computed else None, "tick": frames[-1][0]}
        if actual != expected:
            mismatches.append({"match": match, "expected": expected, "computed": actual})
        try:
            outcome = classify(result, result)
        except ValueError:
            outcome = "unknown"
        winner = result.get("winner")
        if winner in (1, 2):
            wins[winner][outcome] += 1
        records.append({"type": "GAME", "match": match, "p1": result["p1"], "p2": result["p2"], "winner": result.get(f"p{winner}") if winner in (1, 2) else None, "winner_seat": winner, "outcome": outcome, "tick": result["ticks"]})
        for seat in (1, 2):
            rows = sorted((r for r in by_match[match] if r["player"] == seat), key=lambda r: r["turn"])
            orders = {"wall": empty_orders(), "attack": empty_orders()}
            argument_parse_errors = Counter()
            for row in rows:
                for name, error in calls(row):
                    d = orders["wall" if name in WALL else "attack"]
                    if error is None:
                        d["sent"] += 1
                    else:
                        d["refused"] += 1
                        d["reasons"][error] = d["reasons"].get(error, 0) + 1
                        if is_argument_parse_error(error):
                            argument_parse_errors[error] += 1
                for line in row.get("saw", {}).get("last_turn_results", []):
                    name = line.split(" ", 1)[0]
                    if name not in WALL | ATTACK:
                        continue
                    d = orders["wall" if name in WALL else "attack"]
                    if ": refused: " in line:
                        reason = line.split(": refused: ", 1)[1]
                        d["refused"] += 1
                        d["reasons"][reason] = d["reasons"].get(reason, 0) + 1
                    elif line.endswith(": ok"):
                        d["accepted"] += 1
            # Traces need not include every resolution: some turns make no
            # model request. Where command records exist they provide the
            # complete execution outcomes; immediate submission refusals remain
            # in the trace and never appear as command records.
            for names, group in ((WALL, "wall"), (ATTACK, "attack")):
                d = orders[group]
                commands = [e for e in entries if e.get("kind") == "command" and e.get("player") == seat and e.get("cmd") in names]
                submission = Counter(error for row in rows for name, error in calls(row) if name in names and error is not None)
                if commands and len(commands) + sum(submission.values()) == d["sent"]:
                    d["accepted"] = sum(e.get("result", {}).get("ok") is True for e in commands)
                    reasons = Counter(submission)
                    reasons.update(str(e["result"].get("error")) for e in commands if e.get("result", {}).get("ok") is False)
                    d["reasons"] = dict(reasons)
                    d["refused"] = sum(reasons.values())
                d["pending"] = max(0, d["sent"] - d["accepted"] - d["refused"])
                for reason, n in d["reasons"].items():
                    if not any(re.fullmatch(pattern, reason) for pattern in KNOWN_PATTERNS):
                        remaining = n - sum(count for error, count in submission.items() if error == reason and is_argument_parse_error(error))
                        if remaining > 0:
                            unknown[reason] += remaining
            attacks = [e["tick"] for e in entries if e.get("kind") == "command" and e.get("player") == seat and e.get("cmd") in ATTACK and e.get("result", {}).get("ok") is True]
            zero = next((r for r in rows if r["turn"] == 0), None)
            state = zero.get("saw", {}).get("state", {}) if zero else {}
            side = {"type": "SIDE", "match": match, "seat": seat, "model": result[f"p{seat}"], "wall": orders["wall"], "attack": orders["attack"], "camera_refusals": sum(n for reason, n in orders["attack"]["reasons"].items() if reason in CAMERA), "model_turns": len(rows), "slices": sum(e.get("kind") == "end_turn" and e.get("player") == seat for e in entries), "argument_parse_errors": dict(argument_parse_errors), "first_accepted_attack_tick": min(attacks) if attacks else None, "keep_start": state.get("my_buildings", {}).get("keep"), "lord_start": state.get("my_units", {}).get("lord", {}).get("at", original[seat][3:5])}
            records.append(side)
            seat_rows[seat].append(side)
    for seat in (1, 2):
        sides = seat_rows[seat]
        def median(values):
            values = [v for v in values if v is not None]
            return statistics.median(values) if values else None
        records.append({"type": "SEAT", "seat": seat, "wins_by_outcome": dict(wins[seat]), "median_first_accepted_attack_tick": median([s["first_accepted_attack_tick"] for s in sides]), "median_wall_orders": median([s["wall"]["sent"] for s in sides]), "median_camera_refusals": median([s["camera_refusals"] for s in sides]), "median_model_turns": median([s["model_turns"] for s in sides])})
    records.append({"type": "INTEGRITY", "ok": not mismatches, "checked": len(results), "mismatches": mismatches, "unknown_refusals": dict(unknown)})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--results", type=Path)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--league-log", type=Path)
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--telemetry", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    directory = Path("logs/mvm-league") / args.run
    if args.league_log:
        args.league_log.read_text()  # validate the supplied input; it has no match IDs
    records = build_report(read_jsonl(args.results or directory / "results.jsonl"), read_jsonl(args.trace or directory / "trace.jsonl"), args.telemetry, args.logs or directory / "logs")
    for record in records:
        if record["type"] == "INTEGRITY":
            print("INTEGRITY " + (f"OK {record['checked']}/{record['checked']}" if record["ok"] else "FAIL") + " " + json.dumps({k: v for k, v in record.items() if k != "type"}, sort_keys=True))
        else:
            print(record["type"] + " " + json.dumps({k: v for k, v in record.items() if k != "type"}, sort_keys=True))
    if args.out:
        with args.out.open("w") as f:
            for record in records:
                f.write(json.dumps(record, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
