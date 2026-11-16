"""Apply the predeclared R5 continuation rules to completed results."""
import argparse
import json
from pathlib import Path

SOL = "llm:codex/gpt-6.1-sol"
LUNA = "llm:codex/gpt-6-luna"
TERRA = "llm:codex/gpt-6.1-terra"
BOTS = ("rush", "castle2", "assault")


def decisions(rows, mode):
    pairs = [(m, b) for m in (SOL, LUNA) for b in BOTS] if mode == "skip-bots" else [(TERRA, m) for m in (SOL, LUNA)]
    seeds = (1,) if mode == "skip-bots" else (1, 2)
    answer = {}
    for a, b in pairs:
        games = [r for r in rows if "error" not in r and {r.get("p1"), r.get("p2")} == {a, b} and r.get("seed") in seeds]
        for seed in seeds:
            selected = [r for r in games if r["seed"] == seed]
            if len(selected) != 2 or {(r["p1"], r["p2"]) for r in selected} != {(a, b), (b, a)}:
                raise ValueError(f"incomplete or duplicate results for {a} vs {b}, seed {seed}")
            if any("error" in r or r.get("winner") not in (None, 1, 2) or "winner" not in r for r in selected):
                raise ValueError(f"invalid results for {a} vs {b}, seed {seed}")
        if mode == "skip-bots":
            winners = [r[f"p{r['winner']}"] if r["winner"] is not None else None for r in games]
            stop = all(r.get("reason") == "lord dead" for r in games) and winners[0] is not None and winners[0] == winners[1]
        else:
            stop = all(r["winner"] is None for r in games)
        answer[(a, b)] = stop
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="mode", required=True)
    for name in ("skip-bots", "terra-draws"):
        sub = subs.add_parser(name)
        sub.add_argument("--results", required=True, type=Path)
        sub.add_argument("--schedule-in", type=Path)
        sub.add_argument("--schedule-out", type=Path)
    args = parser.parse_args()
    if bool(args.schedule_in) != bool(args.schedule_out):
        parser.error("--schedule-in and --schedule-out must be supplied together")
    if args.mode == "terra-draws" and not args.schedule_in:
        parser.error("terra-draws requires --schedule-in and --schedule-out")
    try:
        rows = [json.loads(line) for line in args.results.read_text().splitlines() if line.strip()]
        result = decisions(rows, args.mode)
        for (a, b), stop in result.items():
            action = ("SKIP" if args.mode == "skip-bots" else "STOP") if stop else ("PLAY" if args.mode == "skip-bots" else "PLAY seed 3")
            print(f"{a} vs {b}: {action}")
        if args.schedule_in:
            schedule = json.loads(args.schedule_in.read_text())
            expected_seed = 2 if args.mode == "skip-bots" else 3
            allowed = {frozenset(pair): stop for pair, stop in result.items()}
            if any(row.get("seed") != expected_seed or frozenset((row.get("p1"), row.get("p2"))) not in allowed for row in schedule):
                raise ValueError("schedule has unexpected pairing or seed")
            filtered = [row for row in schedule if not allowed[frozenset((row["p1"], row["p2"]))]]
            args.schedule_out.write_text(json.dumps(filtered, indent=2) + "\n")
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    main()
