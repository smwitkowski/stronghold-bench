"""Paused-start setup for model-versus-model matches."""


def set_starting_gold(game, real, amount=2000):
    before = {p: real.gold(game.pid, p) for p in (1, 2)}
    for p in (1, 2):
        real.ui_write(real.STOCK + (p - 1) * real.STRIDE + 4 * real.GOODS["gold"], amount, pid=game.pid)
    after = {p: real.gold(game.pid, p) for p in (1, 2)}
    if any(value != amount for value in after.values()):
        raise RuntimeError(f"MVM starting gold setup failed: {after}")
    return before, after
