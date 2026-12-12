"""Score decoded league results.jsonl rows with Bradley-Terry ratings.

Each scored row needs p1, p2, winner (seat 1, seat 2 or null) and unit_id.
Use rate(rows) for ratings and paired_sign_test(rows, a, b) for swapped pairs.
"""

import math
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Any

_Row = Mapping[str, Any]
_UNFINISHED = ("unfinished", "budget_stopped")
ELO_PER_LOGIT = 400.0 / math.log(10.0)


def _win_probability(diff: float) -> float:
    # This runs for every opponent and prior in every bootstrap sweep.
    if diff < -40.0:
        diff = -40.0
    elif diff > 40.0:
        diff = 40.0
    return 1.0 / (1.0 + math.exp(-diff))


def _fit(players, counts):
    # Keep each player's original summation order without scanning unrelated pairs.
    opponents = [[] for _ in players]
    for (a, b), (games, score) in counts.items():
        opponents[a].append((b, games, score))
        opponents[b].append((a, games, games - score))

    # Each player has one virtual draw against a fixed zero-strength reference.
    ratings = [0.0] * len(players)
    for _ in range(200):
        largest = 0.0
        for i in range(len(players)):
            x = ratings[i]
            p = _win_probability(x)
            gradient = 0.5 - p
            curvature = p * (1.0 - p)
            for other, games, score in opponents[i]:
                p = _win_probability(x - ratings[other])
                gradient += score - games * p
                curvature += games * p * (1.0 - p)
            step = max(-2.0, min(2.0, gradient / curvature))
            ratings[i] += step
            largest = max(largest, abs(step))
        if largest < 1e-9:
            break
    return ratings


def _percentile(values, fraction):
    values = sorted(values)
    pos = (len(values) - 1) * fraction
    lower = int(pos)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (pos - lower)


def _latest_matches(rows: Iterable[_Row]) -> list[_Row]:
    """Keep the last attempt in first-seen order. Anonymous rows stay distinct."""
    latest = {}
    for row in rows:
        key = row["match_id"] if "match_id" in row else object()
        latest[key] = row
    return list(latest.values())


def rate(rows: Iterable[_Row], anchor: str = "lord:rat", resamples: int = 2000,
         seed: int = 1, unfinished_as_draws: bool = False) -> dict[str, Any]:
    """Fit ratings; bootstrap whole unit_id groups, preserving paired matches.

    Error rows are excluded before grouping. The anchor is included even if it
    has no games, so disconnected datasets remain comparable only via the prior.
    With unfinished_as_draws, wall_clock-unfinished games count as draws;
    budget-stopped and other unfinished rows stay excluded.
    The returned intervals are percentile intervals, not simultaneous bands.
    """
    if resamples < 1000:
        raise ValueError("resamples must be at least 1000")
    units = defaultdict(list)
    names = {anchor}
    errors = 0
    unfinished = 0
    for row in _latest_matches(rows):
        if "error" in row:
            errors += 1
            continue
        is_unfinished = row.get("status") in _UNFINISHED
        if is_unfinished and not (unfinished_as_draws and row.get("unfinished_reason") == "wall_clock"):
            unfinished += 1
            continue
        p1, p2 = row["p1"], row["p2"]
        winner = None if is_unfinished else row["winner"]
        unit = row["unit_id"]
        if p1 == p2 or winner not in (1, 2, None) or unit is None:
            raise ValueError("invalid match row")
        names.update((p1, p2))
        units[unit].append((p1, p2, winner))
    players = sorted(names)
    index = {name: i for i, name in enumerate(players)}
    stats = {name: {"games": 0, "wins": 0, "draws": 0, "losses": 0} for name in players}
    unit_counts = []
    # Keep first-seen order for seeded draws, but release each group as we count it.
    for unit in list(units):
        counts = defaultdict(lambda: [0, 0.0])
        for p1, p2, winner in units.pop(unit):
            a, b = index[p1], index[p2]
            score = 0.5 if winner is None else float(winner == 1)
            if a > b:
                a, b, score = b, a, 1.0 - score
            counts[(a, b)][0] += 1
            counts[(a, b)][1] += score
            for player, seat in ((p1, 1), (p2, 2)):
                stats[player]["games"] += 1
                result = "draws" if winner is None else "wins" if winner == seat else "losses"
                stats[player][result] += 1
        # Compare contributions in order: _fit sums opponents in insertion order.
        unit_counts.append(tuple(counts.items()))
    del units

    def fit_anchored(counts):
        values = _fit(players, counts)
        shift = values[index[anchor]]
        return [1000.0 + ELO_PER_LOGIT * (value - shift) for value in values]

    # The anchor is fixed for this call, so repeated samples can share the
    # final Elo floats. Keep pair order because it controls summation in _fit.
    @lru_cache(maxsize=128)
    def fit_small(items):
        return fit_anchored(dict(items))

    def fit(selected):
        total = defaultdict(lambda: [0, 0.0])
        for unit in selected:
            for pair, (games, score) in unit:
                total[pair][0] += games
                total[pair][1] += score
        if len(total) <= 3:  # Up to a three-player round robin.
            return fit_small(tuple((pair, tuple(counts)) for pair, counts in total.items()))
        return fit_anchored(total)

    point = fit(unit_counts)
    rng = random.Random(seed)
    draws = range(resamples)
    if all(unit == unit_counts[0] for unit in unit_counts):
        # Every possible resample is identical to the point estimate's input.
        samples = [[value] for value in point]
    else:
        samples = [[] for _ in players]
        for _ in draws:
            sampled = [rng.choice(unit_counts) for _ in unit_counts]
            for bucket, value in zip(samples, fit(sampled)):
                bucket.append(value)
    result = {}
    for i, name in enumerate(players):
        result[name] = {"rating": point[i], "low": _percentile(samples[i], 0.025),
                        "high": _percentile(samples[i], 0.975), **stats[name]}
    return {"players": result, "errors": errors, "unfinished": unfinished}


def _score_for(row: _Row, player: str) -> float:
    if row["winner"] is None:
        return 0.5
    return float(row["winner"] == 1) if row["p1"] == player else float(row["winner"] != 1)


def paired_sign_test(rows: Iterable[_Row], player_a: str, player_b: str) -> dict[str, int | float]:
    """Test complete side-swapped units. Report ties but omit them from the test."""
    players = {player_a, player_b}
    groups = defaultdict(list)
    for row in _latest_matches(rows):
        if "error" in row or row.get("status") in _UNFINISHED:
            continue
        if {row.get("p1"), row.get("p2")} == players:
            groups[row["unit_id"]].append(row)

    positive = negative = ties = 0
    for pair in groups.values():
        if len(pair) != 2 or {row["p1"] for row in pair} != players:
            continue
        score = sum(_score_for(row, player_a) for row in pair)
        if score > 1:
            positive += 1
        elif score < 1:
            negative += 1
        else:
            ties += 1

    # Exact two-sided binomial tail, capped at one (including no decisive pairs).
    n = positive + negative
    # Generate successive C(n, i) from C(n, 0) without recomputing each term.
    coefficient = tail = 1
    for i in range(1, min(positive, negative) + 1):
        coefficient = coefficient * (n - i + 1) // i
        tail += coefficient
    p_value = min(1.0, 2 * tail / 2**n)
    return {"positive": positive, "negative": negative, "ties": ties, "p_value": p_value}
