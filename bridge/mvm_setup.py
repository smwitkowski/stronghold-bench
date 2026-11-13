"""Paused-start setup for model-versus-model matches."""


def set_starting_gold(game, real, amount=2000):
    before = {p: real.gold(game.pid, p) for p in (1, 2)}
    for p in (1, 2):
        real.ui_write(real.STOCK + (p - 1) * real.STRIDE + 4 * real.GOODS["gold"], amount, pid=game.pid)
    after = {p: real.gold(game.pid, p) for p in (1, 2)}
    if any(value != amount for value in after.values()):
        raise RuntimeError(f"MVM starting gold setup failed: {after}")
    return before, after


SETTLE_TICKS = 400  # setup ticks, both seats idle: the disbanded men reach the fire and the starting goods arrive
FOOD_START = ("granary", "apple_orchard")  # what the save's former AI (seat 2) had built before the save was taken


def _side(game, real):
    out = {}
    for p in (1, 2):
        st = real.read_state(game.pid, player=p)
        units = {}
        for u in real.units(game.pid):
            if u["owner"] == p:
                name = real.UNIT_NAMES.get(u["type"])
                if name:
                    units[name] = units.get(name, 0) + 1
        built = sorted(b["type"] for b in real.buildings(game.pid, real.Terrain(game.pid), game.bt_names) if b["owner"] == p)
        out[p] = {"tax": st["tax"], "popularity": st["popularity"], "buildings": built, "units": units}
    return out


def equalize_start(game, real, keeps):
    """mvm.equal_start: make seat 1 start with what seat 2 has. The save was taken after the former AI (seat 2) made
    its opening, so seat 2 has a granary, an apple orchard, tax +1 and 9 spearmen where seat 1 has no food buildings,
    tax 0 and 5 archers. Seat 1 gets the same two buildings (ordered as player 1, paid in wood as seat 2 paid), seat 2
    gets seat 1's tax, and the starting troops that differ are disbanded (seat 1's archers, as many of seat 2's
    spearmen), which leaves each seat the spearmen the game sends in. SETTLE_TICKS setup ticks
    apply the orders and let them settle before either player looks; they are not match ticks (start_tick moves
    with them). Not equalized: the estates and the building
    sites."""
    before = _side(game, real)
    for kind in FOOD_START:
        if kind in before[2]["buildings"] and kind not in before[1]["buildings"]:
            site = game.find_sites(kind, limit=1, near=keeps[1], player=1)
            if not site:
                raise RuntimeError(f"MVM equal start: no site for seat 1's {kind}")
            game.build(kind, site[0]["x"], site[0]["y"], player=1)
    real.set_tax(real.read_state(game.pid, player=1)["tax"], game.pid, player=2)
    army = {p: sorted((u["id"], real.UNIT_NAMES.get(u["type"])) for u in real.units(game.pid)
                      if u["owner"] == p and real.UNIT_NAMES.get(u["type"]) not in (None, "lord")) for p in (1, 2)}
    odd = [i for i, kind in army[1] if kind != "spearman"]
    if odd:
        game.disband(odd, player=1)
        game.disband([i for i, kind in army[2] if kind == "spearman"][:len(odd)], player=2)
    # Setup orders must enter the game before the ticks that settle them.
    game.flush_deferred_effects()
    real.advance(SETTLE_TICKS, game.pid)
    game.start_tick += SETTLE_TICKS
    game._resolve_pending()
    pop = max(real.read_state(game.pid, player=p)["popularity"] for p in (1, 2))
    for p in (1, 2):
        real.ui_write(real.POPULARITY_X100 + (p - 1) * real.STRIDE, int(round(pop * 100)), pid=game.pid)
    after = _side(game, real)
    return {"before": before, "after": after}
