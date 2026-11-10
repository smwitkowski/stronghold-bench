"""Offline checks for Bradley-Terry fitting and paired bootstrap."""
import math
import random

from mvm_rating import rate


def row(a, b, winner, unit):
    return {"p1": a, "p2": b, "winner": winner, "unit_id": unit}


def main():
    names = ["a", "b", "c", "lord:rat"]
    rows = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            for k in range(6):
                # Every unit contains both seat orders.
                unit = f"{a}-{b}-{k}"
                rows.extend([row(a, b, 1, unit), row(b, a, 2, unit)])
    result = rate(rows, resamples=1000)
    ratings = result["players"]
    assert all(ratings[a]["rating"] > ratings[b]["rating"] for a, b in zip(names, names[1:]))
    assert ratings["lord:rat"]["rating"] == 1000.0
    assert all(math.isfinite(p["rating"]) for p in ratings.values())
    print("known order and finite perfect separation: PASS")

    draws = [row(a, b, None, f"{a}-{b}") for i, a in enumerate(names) for b in names[i + 1:]]
    draw_ratings = rate(draws, resamples=1000)["players"]
    assert max(p["rating"] for p in draw_ratings.values()) - min(p["rating"] for p in draw_ratings.values()) < 1
    print("draws-only equality: PASS")

    errors = rate(rows + [{"error": "failed"}], resamples=1000)
    assert errors["errors"] == 1 and errors["players"] == ratings
    print("error rows skipped and counted: PASS")

    # An independent copied unit changes the empirical unit distribution; its
    # percentile interval must change (no universal direction is guaranteed).
    varied = [row("a", "lord:rat", 1, "win1"), row("a", "lord:rat", 1, "win2"),
              row("a", "lord:rat", 2, "loss")]
    original = rate(varied, resamples=1000, seed=5)["players"]["a"]
    duplicate = rate(varied + [row("a", "lord:rat", 2, "loss-copy")], resamples=1000, seed=5)["players"]["a"]
    assert (original["low"], original["high"]) != (duplicate["low"], duplicate["high"])
    print("independent duplicated unit changes bootstrap interval: PASS")

    # Each unit contains one win and one loss. Resampling whole units must
    # therefore leave every bootstrap fit exactly balanced; resampling matches
    # independently would produce nonzero interval width.
    paired = [row("a", "lord:rat", winner, f"pair-{i}")
              for i in range(4) for winner in (1, 2)]
    balanced = rate(paired, resamples=1000, seed=7)["players"]["a"]
    assert balanced["low"] == balanced["high"] == balanced["rating"] == 1000.0
    print("paired bootstrap preserves within-unit outcomes: PASS")

    # Shuffle winners across matches with a fixed seed; the order must break.
    winners = [r["winner"] for r in rows]
    random.Random(17).shuffle(winners)
    shuffled = [dict(r, winner=winner) for r, winner in zip(rows, winners)]
    shuffled_ratings = rate(shuffled, resamples=1000)["players"]
    assert not all(shuffled_ratings[a]["rating"] > shuffled_ratings[b]["rating"] for a, b in zip(names, names[1:]))
    print("winner counterfactual breaks order: PASS")
    print("MVM-RATING-CHECK PASS")


if __name__ == "__main__":
    main()
