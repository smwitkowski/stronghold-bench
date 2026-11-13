"""Match outcome rules, independent of the game's local end screen."""


def decide(alive, tick, cap, scores=None, *, draw_at_cap=False):
    """Return a public outcome, or None while play continues.

    Scores are the market-sales-excluded ``skirmish_score()["score"]`` values.
    The draw band is inclusive, measured against the larger absolute score.
    """
    dead = [p for p in (1, 2) if not alive[p]]
    if len(dead) == 2:
        return {"reason": "both lords dead", "winner": None}
    if dead:
        return {"reason": "lord dead", "winner": 3 - dead[0]}
    if tick < cap:
        return None
    if draw_at_cap:
        return {"reason": "tick cap", "winner": None}
    if scores is None:
        raise ValueError("scores are required at the tick cap")
    a, b = scores[1], scores[2]
    scale = max(abs(a), abs(b))
    winner = None if 20 * abs(a - b) <= scale else (1 if a > b else 2)
    return {"reason": "tick cap", "winner": winner}


def from_game(game, real, *, draw_at_cap=False):
    """Read both lords independently and scores only if needed at the cap."""
    live = real.units(game.pid)
    # Game records the original lord identities at startup. Reading LORD_UID
    # here would incorrectly treat a respawned lord as the original survivor.
    original_uids = {1: game.lord_uid, 2: game.enemy_lords[2]}
    alive = {p: real.lord_alive(game.pid, original_uids[p], live=live, player=p)
             for p in (1, 2)}
    scores = None
    if not draw_at_cap and all(alive.values()) and game.tick >= game.budget:
        scores = {p: real.skirmish_score(game.pid, player=p)["score"] for p in (1, 2)}
    return decide(alive, game.tick, game.budget, scores, draw_at_cap=draw_at_cap)
