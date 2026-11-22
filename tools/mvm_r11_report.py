#!/usr/bin/env python3
"""Report paired Terra-Sol results and R10 checkpoint measurements offline."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

import mvm_r10_report
from mvm_r2_analysis import sign_test

TERRA = "llm:codex/gpt-6.1-terra"
SOL = "llm:codex/gpt-6.1-sol"


def analyze(results, schedule=None):
    """Validate completed, side-swapped pairs and return their statistical report."""
    if not results:
        raise ValueError("no results")
    expected = None
    if schedule is not None:
        expected = {}
        for row in schedule:
            match = row["match_id"]
            if match in expected:
                raise ValueError(f"duplicate scheduled match: {match}")
            expected[match] = row
    grouped = defaultdict(list)
    for row in results:
        grouped[row["match_id"]].append(row)
    successes = []
    error_count = 0
    for match, rows in grouped.items():
        successful = [row for row in rows if "error" not in row]
        error_count += len(rows) - len(successful)
        if len(successful) != 1:
            raise ValueError(f"match {match}: expected exactly one successful result")
        successes.append(successful[0])
    seen = set()
    pairs = defaultdict(list)
    categories, seats, models = Counter(), Counter(), Counter()
    for row in successes:
        match = row["match_id"]
        seen.add(match)
        if expected is not None:
            if match not in expected or any(row.get(k) != v for k, v in expected[match].items()):
                raise ValueError(f"schedule mismatch: {match}")
        if {row["p1"], row["p2"]} != {TERRA, SOL}:
            raise ValueError(f"invalid models: {match}")
        seed = row["seed"]
        if type(seed) is not int:
            raise ValueError(f"invalid seed: {match}")
        winner = row["winner"]
        if winner is not None and (type(winner) is not int or winner not in (1, 2)):
            raise ValueError(f"invalid winner: {match}")
        category = mvm_r10_report.classify(row, row)
        categories[category] += 1
        if winner is not None:
            seats[str(winner)] += 1
            models[row[f"p{winner}"]] += 1
        pairs[seed].append(row)
    if expected is not None and seen != set(expected):
        raise ValueError(f"missing scheduled matches: {sorted(set(expected) - seen)}")
    records = [{"type": "ERRORS", "count": error_count,
                "rows": [row for row in results if "error" in row]}]
    for seed, pair in sorted(pairs.items()):
        if len(pair) != 2 or {(r["p1"], r["p2"]) for r in pair} != {(TERRA, SOL), (SOL, TERRA)}:
            raise ValueError(f"seed {seed}: expected two side-swapped games")
        score = sum(0.5 if r["winner"] is None else
                    1.0 if r[f"p{r['winner']}"] == TERRA else 0.0 for r in pair)
        records.append({"type": "PAIR", "seed": seed, "terra_score": score})
    positives = sum(r["terra_score"] > 1 for r in records if r["type"] == "PAIR")
    negatives = sum(r["terra_score"] < 1 for r in records if r["type"] == "PAIR")
    p = sign_test(positives, negatives)
    conclusion = ("separated: Terra" if positives > negatives else "separated: Sol") if p is not None and p < 0.05 else "not separated"
    records.append({"type": "SIGN_TEST", "non_tied": positives + negatives,
                    "positives": positives, "negatives": negatives,
                    "p_value": p, "conclusion": conclusion})
    records.append({"type": "OUTCOMES", "lord_kills": categories["lord kill"],
                    "lord_health_decisions": categories["lord-health decision"],
                    "draws": categories["draw"],
                    "wins_by_seat": {str(s): seats[str(s)] for s in (1, 2)},
                    "wins_by_model": {model: models[model] for model in (TERRA, SOL)}})
    return records


def build_report(results, telemetry, logs, schedule=None, key=None):
    records = analyze(results, schedule)
    successes = [row for row in results if "error" not in row]
    records.extend(r for r in mvm_r10_report.build_report(successes, telemetry, logs, key)
                   if r["type"] == "SIDE")
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--telemetry", type=Path, required=True)
    parser.add_argument("--schedule", type=Path)
    args = parser.parse_args()
    directory = Path("logs/mvm-league") / args.run
    try:
        results = mvm_r10_report.read_jsonl(directory / "results.jsonl")
        schedule = json.loads(args.schedule.read_text()) if args.schedule else None
        key_file = directory / "log.key"
        key = key_file.read_text().strip().encode() if key_file.exists() else None
        records = build_report(results, args.telemetry, directory / "logs", schedule, key)
        for record in records:
            print(record["type"] + " " + json.dumps({k: v for k, v in record.items() if k != "type"}, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"report: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
