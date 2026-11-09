"""Pure Rush match adjudication; inputs must come from referee-owned game state."""


def adjudicate(lord1_alive, lord2_alive, *, at_cap=False, scores=None):
    """Return a public result or None while play continues.

    Scores are the market-sales-excluded ``score`` values, not ``game_score``.
    The inclusive five-percent band uses the larger absolute score as its
    denominator, including for zero or negative scores. Lord deaths take
    precedence over the cap; simultaneous deaths are a draw.
    """
    if not lord1_alive or not lord2_alive:
        winner = 2 if lord2_alive else 1 if lord1_alive else None
        return {"reason": "lord death", "winner": winner,
                "result": "win" if winner else "draw"}
    if not at_cap:
        return None
    if scores is None or len(scores) != 2 or any(type(s) is not int for s in scores):
        raise ValueError("two integer market-sales-excluded scores are required at the cap")
    a, b = scores
    draw = 20 * abs(a - b) <= max(abs(a), abs(b))
    winner = None if draw else (1 if a > b else 2)
    return {"reason": "score cap", "winner": winner,
            "result": "win" if winner else "draw"}
