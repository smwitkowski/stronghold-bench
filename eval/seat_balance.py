"""Screen an arena for seat bias using verified, scripted mirror games."""
import argparse
import math
import os
from pathlib import Path

from env.opponents import POLICIES
from .league import run_league, run_match, schedule
from .verify import read_log, verify


def sign_test(p1, p2):
    """Two-sided exact binomial tail over decisive seeds only."""
    n = p1 + p2
    if not n:
        return None
    tail = sum(math.comb(n, k) for k in range(min(p1, p2) + 1))
    return min(1.0, 2 * tail / 2**n)


def verified_winners(games, results):
    pending = {game["match_id"]: game for game in games}
    winners = {}
    terminal_macs = set()
    for row in read_log(results):
        match = row["match_id"]
        game = pending.pop(match, None)
        if not game or any(row.get(k) != v for k, v in game.items()) or row["status"] != "finished":
            raise ValueError(f"unexpected or unfinished match {match}")
        key = (results.parent / "keys" / f"{match}.key").read_bytes()
        entries = read_log(results.parent / f"{match}.jsonl")
        audit = verify(entries, key)
        outcome = audit["outcome"]
        if (not audit["valid"] or not outcome or outcome.get("error")
                or not audit["slices"] or audit["slices"][-1]["match_over"] != outcome
                or audit["start"]["seed"] != game["seed"]
                or audit["start"]["scenario_name"] != game["scenario"]
                or outcome != row["outcome"] or outcome["winner"] != row["winner"]
                or outcome["winner"] not in (1, 2, None)):
            raise ValueError(f"invalid or mismatched episode {match}")
        # The verified terminal MAC commits to the entire chain, even if JSON is reformatted.
        terminal = entries[-1]["mac"]
        if terminal in terminal_macs:
            raise ValueError(f"duplicate episode evidence for {match}")
        terminal_macs.add(terminal)
        winners.setdefault(game["p1"], []).append(outcome["winner"])
    if pending:
        raise ValueError(f"missing results for {', '.join(pending)}")
    return winners


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--policies", nargs="+", choices=sorted(POLICIES),
                        default=["rush", "economy", "ranged_rush"])
    parser.add_argument("--seeds", nargs="+", type=int, default=list(range(1, 7)))
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--max-seconds", type=int, default=600,
                        help="wall-clock play limit per match; raise it for long tick budgets")
    args = parser.parse_args(argv)
    if not 0 < args.alpha <= 1 or args.jobs < 1 or args.max_seconds < 1:
        parser.error("require 0 < alpha <= 1, jobs >= 1 and max-seconds >= 1")
    if not args.image.strip() or any(not 0 < seed < 2**31 for seed in args.seeds):
        parser.error("require an image and positive signed 32-bit seeds")
    if len(set(args.seeds)) != len(args.seeds) or len(set(args.policies)) != len(args.policies):
        parser.error("seeds and policies must be unique")
    # League match IDs omit scenario and image. Never resume a different panel.
    if args.output.exists() and any(args.output.iterdir()):
        parser.error("choose a new or empty output directory")
    games = [game for policy in args.policies
             for game in schedule([policy, policy], args.seeds, args.scenario)[::2]]
    previous = os.environ.get("BENCH_IMAGE")
    os.environ["BENCH_IMAGE"] = args.image
    try:
        results = run_league(games, args.output, run_match, jobs=args.jobs, budget=0, max_seconds=args.max_seconds)
    finally:
        if previous is None:
            del os.environ["BENCH_IMAGE"]
        else:
            os.environ["BENCH_IMAGE"] = previous
    winners = verified_winners(games, results)
    print("policy          P1  P2  draws  exact p  gate")
    failed = False
    for policy in args.policies:
        votes = winners[policy]
        a, b, draws = (votes.count(w) for w in (1, 2, None))
        p = sign_test(a, b)
        sweep = max(a, b) == len(votes)
        fail = sweep or (p is not None and p < args.alpha)
        failed |= fail
        label = "FAIL" if fail else "PASS" if p is not None else "NO DECISIONS"
        value = f"{p:.6g}" if p is not None else "—"
        print(f"{policy:14} {a:3} {b:3} {draws:6} {value:>8}  {label}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
