"""Bradley-Terry ratings and unit-level bootstrap intervals for MVM matches."""

import math
import random
from collections import defaultdict

ELO_PER_LOGIT = 400.0 / math.log(10.0)


def _fit(players, counts):
    # Each player has one virtual draw against a fixed zero-strength reference.
    ratings = [0.0] * len(players)
    for _ in range(200):
        largest = 0.0
        for i in range(len(players)):
            x = ratings[i]
            p = 1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, x))))
            gradient = 0.5 - p
            curvature = p * (1.0 - p)
            for (a, b), (games, score) in counts.items():
                if i != a and i != b:
                    continue
                other = b if i == a else a
                diff = max(-40.0, min(40.0, x - ratings[other]))
                p = 1.0 / (1.0 + math.exp(-diff))
                gradient += (score if i == a else games - score) - games * p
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


def rate(rows, anchor="lord:rat", resamples=2000, seed=1):
    """Fit ratings; bootstrap whole unit_id groups, preserving paired matches.

    Error rows are excluded before grouping. The anchor is included even if it
    has no games, so disconnected datasets remain comparable only via the prior.
    The returned intervals are percentile intervals, not simultaneous bands.
    """
    if resamples < 1000:
        raise ValueError("resamples must be at least 1000")
    units = defaultdict(list)
    names = {anchor}
    errors = 0
    for row in rows:
        if "error" in row:
            errors += 1
            continue
        p1, p2, winner, unit = (row[k] for k in ("p1", "p2", "winner", "unit_id"))
        if p1 == p2 or winner not in (1, 2, None) or unit is None:
            raise ValueError("invalid match row")
        names.update((p1, p2))
        units[unit].append((p1, p2, winner))
    players = sorted(names)
    index = {name: i for i, name in enumerate(players)}
    stats = {name: {"games": 0, "wins": 0, "draws": 0, "losses": 0} for name in players}
    unit_counts = []
    for matches in units.values():
        counts = defaultdict(lambda: [0, 0.0])
        for p1, p2, winner in matches:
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
        unit_counts.append(dict(counts))

    def fit(selected):
        total = defaultdict(lambda: [0, 0.0])
        for unit in selected:
            for pair, (games, score) in unit.items():
                total[pair][0] += games
                total[pair][1] += score
        values = _fit(players, total)
        shift = values[index[anchor]]
        return [1000.0 + ELO_PER_LOGIT * (value - shift) for value in values]

    point = fit(unit_counts)
    samples = [[] for _ in players]
    rng = random.Random(seed)
    for _ in range(resamples):
        sampled = [rng.choice(unit_counts) for _ in unit_counts] if unit_counts else []
        for bucket, value in zip(samples, fit(sampled)):
            bucket.append(value)
    result = {}
    for i, name in enumerate(players):
        result[name] = {"rating": point[i], "low": _percentile(samples[i], 0.025),
                        "high": _percentile(samples[i], 0.975), **stats[name]}
    return {"players": result, "errors": errors}
