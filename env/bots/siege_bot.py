"""Conservative economy and mobile siege policy for CPU ladder experiments."""
from crusader import CrusaderError

from .config import BotConfig
from .stronghold_bot import StrongholdBot, _dist2


SIEGE = BotConfig(name="siege", taxes_max=3, highest_popularity=75,
                  lowest_popularity=60, double_rations_food=100,
                  build_market=True, sell_surplus_wood=65, sell_surplus_stone=50,
                  def_unit="slinger", def_total=6, attack_unit="assassin",
                  attack_size=10, siege_engine="battering_ram", siege_engineers=6)


class SiegeBot(StrongholdBot):
    """Develop income, retain a guard, then breach and attack the lord.

    The engine builders automatically crew their engine; dedicate separate engineers
    to each tent rather than repeatedly selecting a crew that is already committed.
    """
    RESERVE = 250
    ASSAULT_TURN = 24

    def __init__(self, player=1):
        super().__init__(SIEGE, player)
        self.tent_turn = {}

    def _sync_pools(self, own_units):
        soldiers = [u for u in own_units if u.get("type") not in
                    ("battering_ram", "catapult", "trebuchet", "siege_tower",
                     "portable_shield", "fire_ballista")]
        super()._sync_pools(soldiers)

    def _builder_step(self, game, state, keep):
        counts = {}
        for b in state.get("buildings", []):
            counts[b.get("type")] = counts.get(b.get("type"), 0) + 1
        pop = state.get("population", 8)
        housing = state.get("housing", 8)
        # Build one at a time so the next slice observes actual stock and workers.
        plans = [("granary", 1, 5), ("woodcutter", 2, 3),
                 ("apple_orchard", 2, 5), ("hovel", min(4, counts.get("hovel", 0) + 1) if housing - pop <= 2 else 0, 6),
                 ("market", 1, 5), ("woodcutter", min(5, max(2, pop // 5)), 3),
                 ("apple_orchard", min(6, max(2, pop // 4)), 5),
                 ("mercenary_post", 1, 10), ("engineers_guild", 1, 10)]
        for kind, want, wood in plans:
            if counts.get(kind, 0) >= want or state.get("stock", {}).get("wood", 0) < wood:
                continue
            if kind == "engineers_guild" and state.get("gold", 0) < self.RESERVE + 100:
                continue
            try:
                near = (keep["x"] + 3, keep["y"] + 3) if keep else None
                sites = game.find_sites(kind, limit=1, near=near)
                if sites:
                    self.order(game, "build", kind, sites[0]["x"], sites[0]["y"])
                    return
            except CrusaderError:
                continue

    def _recruit_step(self, game, state):
        # Leave room for a tent queued in the same slice, as state is a snapshot.
        gold = max(0, state.get("gold", 0) - self.RESERVE - 150)
        idle = state.get("idle_peasants", 0)
        buildings = {b.get("type") for b in state.get("buildings", [])}
        plans = [("slinger", 6 - len(self.pools["home_guard"]), 12, "mercenary_post"),
                 ("engineer", 6 - len(self.pools["engineers"]), 30, "engineers_guild"),
                 ("assassin", 18 - len(self.pools["assault_wave"]), 60, "mercenary_post")]
        for kind, want, cost, building in plans:
            n = min(max(0, want), max(0, idle - 2), gold // cost, 10)
            if n and building in buildings:
                if self.order(game, "recruit", kind, n) is not None:
                    gold -= n * cost
                    idle -= n

    def _offense_step(self, game, state, keep):
        if state.get("peace_ticks_left", 0) > 0 or not keep:
            return
        own = self._own_units(state)
        enemies = [u for u in state.get("units", []) + (state.get("enemy") or {}).get("units", [])
                   if u.get("owner") not in (None, 0, self.player)]
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
        lord = next ( (u for u in enemies if u.get("type") == "lord"), None)
        if not lord and dots:
            try:
                game.look(dots[0][0], dots[0][1])
                state = game.state()  # look changes the camera; it does not return observations
                enemies = state.get("units", []) + (state.get("enemy") or {}).get("units", [])
                lord = next((u for u in enemies if u.get("owner") not in (None, 0, self.player)
                             and u.get("type") == "lord"), None)
            except CrusaderError:
                pass
        enemy = state.get("enemy") or {}
        walls = [w for w in enemy.get("walls", []) if len(w) >= 3 and w[2] not in (0, self.player)]
        gate = next((b for b in enemy.get("buildings", []) if b.get("type") in
                     ("gatehouse", "gatehouse_turned", "large_gatehouse", "large_gatehouse_turned")), None)
        engineers = sorted(self.pools["engineers"])
        # At most one of each engine; retry only if it failed to appear after walking/building time.
        for kind, crew, offset in (("battering_ram", 4, 0), ("catapult", 2, 4)):
            engines = [u for u in own if u.get("type") == kind]
            if not engines and walls and len(engineers) >= offset + crew and state.get("gold", 0) >= self.RESERVE + 150:
                if self.turn - self.tent_turn.get(kind, -100) >= 8:
                    try:
                        sites = game.find_sites(kind, limit=1, near=(keep["x"] + 5, keep["y"] + 5))
                        if sites and self.order(game, "build_siege", engineers[offset:offset + crew], kind,
                                                sites[0]["x"], sites[0]["y"]) is not None:
                            self.tent_turn[kind] = self.turn
                            break
                    except CrusaderError:
                        pass
            if engines and walls:
                ids = [u["id"] for u in engines]
                wall = min(walls, key=lambda w: _dist2(w[0], w[1], keep["x"], keep["y"]))
                if kind == "battering_ram" and gate:
                    self.order(game, "attack_building", ids, gate["id"])
                elif kind == "catapult" and _dist2(engines[0]["x"], engines[0]["y"], wall[0], wall[1]) > 25 ** 2:
                    dx, dy = keep["x"] - wall[0], keep["y"] - wall[1]
                    distance = max(1, (dx * dx + dy * dy) ** 0.5)
                    x = max(0, min(399, round(wall[0] + 20 * dx / distance)))
                    y = max(0, min(399, round(wall[1] + 20 * dy / distance)))
                    self.order(game, "move", ids, x, y)
                else:
                    self.order(game, "attack_wall", ids, wall[0], wall[1])
        wave = sorted(self.pools["assault_wave"])
        if self.turn >= self.ASSAULT_TURN and len(wave) >= 6:
            if lord:
                self.order(game, "attack", wave, lord["id"])
            elif dots:
                self.order(game, "move", wave, dots[0][0], dots[0][1])
