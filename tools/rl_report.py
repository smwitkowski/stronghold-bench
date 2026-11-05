"""Report of a tools/rl_search.py run: the training episodes (all on training seeds, none in TEST_SEEDS), the learning
curve (mean reward per generation) and the held-out result (initial vs best parameters on the same TEST_SEEDS: means,
SDs, the paired mean difference with a 95% t interval, and the win counts).
  python3 tools/rl_report.py DIR"""
import json
import statistics
import sys
from pathlib import Path

TEST_SEEDS = set(range(1, 101))  # tools/rl_env.py
T975 = {19: 2.093, 29: 2.045, 39: 2.023}  # two-sided 95% t quantiles by degrees of freedom


def main(d):
    d = Path(d)
    eps = [json.loads(l) for l in open(d / "episodes.jsonl")]
    bad = [e for e in eps if e["seed"] in TEST_SEEDS]
    errs = [e for e in eps if e.get("reward") is None]
    print(f"TRAIN {'OK' if eps and not bad else 'FAIL'} n={len(eps)} episodes, {len(errs)} errors, "
          f"{len(bad)} on held-out seeds, {len({e['seed'] for e in eps})} distinct training seeds")
    gens = sorted({e["gen"] for e in eps})
    curve = [(g, statistics.mean(e["reward"] or 0 for e in eps if e["gen"] == g),
              sum(1 for e in eps if e["gen"] == g and e.get("won")) / sum(1 for e in eps if e["gen"] == g)) for g in gens]
    print("CURVE gen: mean reward / win rate  " + "  ".join(f"{g}: {m:.2f}/{w:.0%}" for g, m, w in curve))
    centre = [(e["gen"], e["reward"] or 0) for e in eps if e["cand"] == 0]  # the search mean, played each generation
    print("CENTRE gen: reward of the current mean params  " + "  ".join(f"{g}: {r:.2f}" for g, r in centre))
    ev = d / "eval.jsonl"
    if not ev.exists():
        print("HELDOUT not run yet")
        return 0 if eps and not bad else 1
    rows = [json.loads(l) for l in open(ev)]
    by = {w: {r["seed"]: r["reward"] or 0 for r in rows if r["which"] == w} for w in ("initial", "best")}
    seeds = sorted(set(by["initial"]) & set(by["best"]))
    ini, best = [by["initial"][s] for s in seeds], [by["best"][s] for s in seeds]
    diff = [b - i for i, b in zip(ini, best)]
    n = len(diff)
    half = T975.get(n - 1, 2.0) * statistics.stdev(diff) / n ** 0.5 if n > 1 else float("nan")
    md = statistics.mean(diff)
    wins = {w: sum(1 for r in rows if r["which"] == w and r.get("won")) for w in by}
    print(f"HELDOUT initial {statistics.mean(ini):.2f}±{statistics.stdev(ini):.2f} best {statistics.mean(best):.2f}±"
          f"{statistics.stdev(best):.2f} diff {md:.2f} [{md - half:.2f}, {md + half:.2f}] on {n} TEST_SEEDS "
          f"(wins {wins['initial']}/{n} -> {wins['best']}/{n}); {len(rows)} eval rows")
    return 0 if eps and not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
