"""Paused-start setup for model-versus-model matches."""


def set_starting_gold(game, real, amount=2000):
    before = {p: real.gold(game.pid, p) for p in (1, 2)}
    for p in (1, 2):
        real.ui_write(real.STOCK + (p - 1) * real.STRIDE + 4 * real.GOODS["gold"], amount, pid=game.pid)
    after = {p: real.gold(game.pid, p) for p in (1, 2)}
    if any(value != amount for value in after.values()):
        raise RuntimeError(f"MVM starting gold setup failed: {after}")
    return before, after


def equalize_start(game, real):
    """mvm.equal_start: undo the opening the save's former AI (seat 2) made before the save was taken, so both seats
    start like seat 1: no granary, no apple orchard, tax 0. The orders are queued as player 2 and run in one setup tick
    before the match's tick 0. Not equalized: the starting troops (seat 1 has 5 archers, seat 2 has 9 spearmen) and the estates."""
    removed = []
    for b in real.buildings(game.pid, real.Terrain(game.pid), game.bt_names):
        if b["owner"] == 2 and b["type"] in ("granary", "apple_orchard"):
            real.demolish(b["id"], b["uid"], game.pid, player=2)
            removed.append(b["type"])
    real.set_tax(3, game.pid, player=2)  # raw 3 = SDK tax 0, seat 1's setting
    # One setup tick applies the orders before either player looks; it is not a match tick (start_tick moves with it).
    real.advance(1, game.pid)
    game.start_tick += 1
    left = [b["type"] for b in real.buildings(game.pid, real.Terrain(game.pid), game.bt_names)
            if b["owner"] == 2 and b["type"] in ("granary", "apple_orchard")]
    if left or real.read_state(game.pid, player=2).get("tax") != real.read_state(game.pid, player=1).get("tax"):
        raise RuntimeError(f"MVM equal start failed: seat 2 still has {left} or a different tax")
    return sorted(removed)
