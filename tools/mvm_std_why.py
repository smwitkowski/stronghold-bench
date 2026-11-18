"""Summarize Sol-vs-Luna arrival, last observed lord location and population."""
import argparse
import gzip
import json
import math
from pathlib import Path
from statistics import median

import mvm_report


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def measure(tel, entries, a, b):
    meta = tel["meta"]
    seats = {meta["p1"]: 1, meta["p2"]: 2}
    if set(seats) != {a, b}:
        raise ValueError("telemetry policies do not match requested pairing")
    sol, luna = seats[a], seats[b]
    report = mvm_report.facts(tel, entries)
    arrival = report["seats"][sol]["arrived_at_enemy_keep"]
    location = None
    # Only describe Luna's last observed position as a death location when she lost by lord kill.
    if meta.get("winner") == sol and meta.get("reason") == "lord dead":
        for tick, units in reversed(tel["frames"]):
            lord = next ( (u for u in units if u[1] == "lord" and u[2] == luna), None)
            if lord is not None:
                u, v = lord[3:5]
                def distance(seat):
                    ku, kv = report["keeps"][seat]
                    return math.hypot(2 * (u - ku), v - kv)
                # report.facts uses 8-pixel units; one screen-cell width is 16 pixels.
                home_distance = distance(luna)
                zone = "home" if home_distance <= 30 else "enemy keep" if distance(sol) <= 30 else "field"
                location = {"distance_cells": home_distance / 2, "zone": zone, "last_seen_tick": tick}
                break
    population = None
    if arrival is not None:
        samples = [(tick, values.get(str(luna), {}).get("population"))
                   for tick, values in tel.get("economy", []) if tick <= arrival]
        samples = [(tick, value) for tick, value in samples if value is not None]
        if samples:
            tick, value = max(samples, key=lambda sample: sample[0])
            population = {"value": value, "source": "telemetry economy", "sample_tick": tick}
    return {"match": meta["match_id"], "winner": meta.get("winner"),
            "winner_policy": meta.get(f"p{meta['winner']}") if meta.get("winner") else None,
            "reason": meta.get("reason"), "arrival_tick": arrival,
            "luna_lord_last_observed": location, "luna_population_at_arrival": population}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", required=True)
    parser.add_argument("--telemetry", action="append", required=True)
    parser.add_argument("--a", required=True, help="Sol policy")
    parser.add_argument("--b", required=True, help="Luna policy")
    parser.add_argument("--dir", default="logs/mvm-league")
    args = parser.parse_args()
    if len(args.run) != len(args.telemetry):
        parser.error("supply one --telemetry directory for each --run, in the same order")
    if args.a == args.b:
        parser.error("--a and --b must differ")
    rows = []
    for run, telemetry in zip(args.run, args.telemetry):
        directory = Path(args.dir) / run
        for result in read_jsonl(directory / "results.jsonl"):
            if "error" in result or {result.get("p1"), result.get("p2")} != {args.a, args.b}:
                continue
            match = result["match_id"]
            with gzip.open(Path(telemetry) / (match + ".telemetry.json.gz"), "rt") as stream:
                tel = json.load(stream)
            if tel["meta"]["match_id"] != match or any(tel["meta"][f"p{p}"] != result[f"p{p}"] for p in (1, 2)):
                raise ValueError(f"telemetry does not match result {match}")
            entries = read_jsonl(directory / "logs" / (match + ".jsonl"))
            row = {"run": run, **measure(tel, entries, args.a, args.b)}
            rows.append(row)
            print(json.dumps(row, sort_keys=True))
    for name, values in (
        ("arrival_tick", [r["arrival_tick"] for r in rows if r["arrival_tick"] is not None]),
        ("luna_lord_distance_cells", [r["luna_lord_last_observed"]["distance_cells"] for r in rows if r["luna_lord_last_observed"] is not None]),
        ("luna_population_at_arrival", [r["luna_population_at_arrival"]["value"] for r in rows if r["luna_population_at_arrival"] is not None]),
    ):
        print(json.dumps({"metric": name, "median": median(values) if values else None, "count": len(values)}, sort_keys=True))
    print("Open questions: lord location is the last sampled position, not necessarily the death position; missing arrivals, deaths, or population samples are null. Distance uses 16-pixel screen-cell widths; zone uses report.facts' 30-unit (8-pixel) radius.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
