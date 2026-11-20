#!/usr/bin/env python3
"""Summarize R10 results and replay telemetry without running a game.

--league-log is a directory of per-match logs, or a single match log for a
one-game input. By default, logs and results are read from logs/mvm-league/RUN.
JSONL output contains the same GAME, SIDE and TOTALS records printed to stdout.
Snapshots past the game end are null, not extrapolated.
"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path

import mvm_behaviour as behaviour
import mvm_replay


def read_jsonl(path):
    with Path(path).open() as f:
        return [json.loads(line) for line in f if line.strip()]


def classify(result, outcome):
    winner = result.get("winner")
    if winner is None:
        return "draw"
    reason = outcome.get("reason", result.get("reason", ""))
    if reason == "lord dead":
        return "lord kill"
    if (outcome.get("tiebreak", result.get("tiebreak")) == "lord_health"
            or reason in ("lord health", "lord_health", "lord health tiebreak")):
        return "lord-health decision"
    raise ValueError(f"unrecognized winning outcome: {reason!r}")


def build_report(results, telemetry, logs, key=None):
    records = []
    totals = defaultdict(Counter)
    for result in results:
        if "error" in result:
            raise ValueError(f"failed match {result.get('match_id')}: {result['error']}")
        match = result["match_id"]
        log_path = logs / (match + ".jsonl") if logs.is_dir() else logs
        entries = read_jsonl(log_path)
        if key is not None:
            mvm_replay.verify(entries, key)
        slices = mvm_replay.slices(entries)
        outcome = slices[-1]["match_over"]
        if not isinstance(outcome, dict):
            raise ValueError(f"{match}: missing signed outcome")
        if outcome.get("winner") != result.get("winner") or outcome.get("reason") != result.get("reason"):
            raise ValueError(f"{match}: result differs from match log")
        starts, elapsed = {}, 0
        for entry in slices:
            starts[entry["slice"]] = elapsed
            elapsed += entry["ticks_run"]
        end = result["ticks"]
        if end != elapsed:
            raise ValueError(f"{match}: result ticks differ from match log")
        with gzip.open(telemetry / (match + ".telemetry.json.gz"), "rt") as f:
            tel = json.load(f)
        category = classify(result, outcome)
        pairing = sorted((result["p1"], result["p2"]))
        winner = result.get("winner")
        records.append({"type": "GAME", "match": match, "pairing": pairing,
                        "p1": result["p1"], "p2": result["p2"], "outcome": category,
                        "tick": end, "winner": result[f"p{winner}"] if winner in (1, 2) else None})
        totals[("pairing", *pairing)][category] += 1
        for seat in (1, 2):
            policy = result[f"p{seat}"]
            totals[("seat", seat)][category] += 1
            orders = [e for e in entries if e.get("kind") == "command" and e.get("player") == seat]
            def at(tick):
                if tick > end:
                    return None
                snap = behaviour.snapshot(tel, seat, tick)
                frame = behaviour.at(tel["frames"], tick)
                snap["military_units"] = sum(isinstance(u[1], str) and u[1] != "lord" and u[2] == seat for u in frame)
                snap["sample_ticks"]["frames"] = max(t for t, _ in tel["frames"] if t <= tick)
                snap["execution_refused_so_far"] = sum(e.get("result", {}).get("ok") is False and starts[e["slice"]] <= tick for e in orders)
                return snap
            attack = next((starts[e["slice"]] for e in orders if e.get("cmd") in behaviour.ATTACKS and e.get("result", {}).get("ok") is True), None)
            seat_orders = result.get("orders", {}).get(str(seat), {})
            records.append({"type": "SIDE", "match": match, "seat": seat, "policy": policy,
                            "submission_refused_total": seat_orders.get("refused"),
                            "execution_refused_total": seat_orders.get("execution_refused"),
                            "at_4800": at(4800), "at_14400": at(14400), "end": at(end),
                            "first_accepted_attack_tick": attack,
                            "first_damage_taken_tick": behaviour.first_damage(tel, seat)})
    for group, counts in sorted(totals.items(), key=lambda item: str(item[0])):
        records.append({"type": "TOTALS", "group": group[0],
                        "pairing": list(group[1:]) if group[0] == "pairing" else None,
                        "seat": group[1] if group[0] == "seat" else None,
                        "lord_kills": counts["lord kill"], "lord_health_decisions": counts["lord-health decision"],
                        "draws": counts["draw"]})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--telemetry", type=Path, required=True)
    parser.add_argument("--results", type=Path)
    parser.add_argument("--league-log", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    directory = Path("logs/mvm-league") / args.run
    results = args.results or directory / "results.jsonl"
    logs = args.league_log or directory / "logs"
    key_file = directory / "log.key"
    key = key_file.read_text().strip().encode() if key_file.exists() else None
    records = build_report(read_jsonl(results), args.telemetry, logs, key)
    for record in records:
        print(record["type"] + " " + json.dumps({k: v for k, v in record.items() if k != "type"}, sort_keys=True))
    if args.out:
        with args.out.open("w") as f:
            for record in records:
                f.write(json.dumps(record, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
