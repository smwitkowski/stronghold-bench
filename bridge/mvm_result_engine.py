"""Match outcome rules, independent of the game's local end screen."""


def decide(alive, tick, cap, scores=None, *, draw_at_cap=False, cap_rule=None,
           health=None, full_health=None):
    """Return a public outcome, or None while play continues.

    The optional lord-health rule compares fractions using integer arithmetic.
    Otherwise scores use the inclusive relative band of the original rule.
    """
    dead = [p for p in (1, 2) if not alive[p]]
    if len(dead) == 2:
        return {"reason": "both lords dead", "winner": None}
    if dead:
        return {"reason": "lord dead", "winner": 3 - dead[0]}
    if tick < cap:
        return None
    if cap_rule is not None:
        if cap_rule != "lord_health":
            raise ValueError(f"unknown cap rule: {cap_rule}")
        if health is None or full_health is None or any(
            type(health[p]) is not int or type(full_health[p]) is not int
            or health[p] <= 0 or full_health[p] <= 0 for p in (1, 2)
        ):
            raise ValueError("positive integer lord health and starting health are required")
        delta = health[1] * full_health[2] - health[2] * full_health[1]
        winner = None if 20 * abs(delta) <= full_health[1] * full_health[2] else (1 if delta > 0 else 2)
        return {"reason": "lord health", "winner": winner, "tiebreak": "lord_health"}
    if draw_at_cap:
        return {"reason": "tick cap", "winner": None}
    if scores is None:
        raise ValueError("scores are required at the tick cap")
    a, b = scores[1], scores[2]
    scale = max(abs(a), abs(b))
    winner = None if 20 * abs(a - b) <= scale else (1 if a > b else 2)
    return {"reason": "tick cap", "winner": winner}


def from_game(game, real, *, draw_at_cap=False, cap_rule=None, full_health=None):
    """Read both lords independently and scores only if needed at the cap."""
    live = real.units(game.pid)
    # Game records the original lord identities at startup. Reading LORD_UID
    # here would incorrectly treat a respawned lord as the original survivor.
    original_uids = {1: game.lord_uid, 2: game.enemy_lords[2]}
    alive = {p: real.lord_alive(game.pid, original_uids[p], live=live, player=p)
             for p in (1, 2)}
    at_cap = all(alive.values()) and game.tick >= game.budget
    scores = None
    health = None
    if at_cap and cap_rule == "lord_health":
        health = {p: next(u["hp"] for u in live if u["uid"] == original_uids[p] and u["owner"] == p)
                  for p in (1, 2)}
    elif at_cap and cap_rule is None and not draw_at_cap:
        scores = {p: real.skirmish_score(game.pid, player=p)["score"] for p in (1, 2)}
    return decide(alive, game.tick, game.budget, scores, draw_at_cap=draw_at_cap,
                  cap_rule=cap_rule, health=health, full_health=full_health)
