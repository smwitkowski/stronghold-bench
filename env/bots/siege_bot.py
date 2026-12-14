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
    SITE_RETRY_TURNS = 12
    SIEGE_ENGAGEMENT_TURNS = 6
    ARMED_WAVE = 26
    ARMED_WAVE_WAIT = 10
    # With a gate under attack, hold the wave until it falls. On Saladin the ram walks ~30 turns at full
    # gate health, then takes 150 hp (of 1000) a turn and the gate falls 37-39 turns after engagement.
    # Dispatch anyway once its health stops dropping (health is shown in 10% steps) or at the cap.
    GATE_STALL_TURNS = 4
    GATE_HOLD_CAP = 3 * (SIEGE_ENGAGEMENT_TURNS + ARMED_WAVE_WAIT)

    def __init__(self, player=1):
        super().__init__(SIEGE, player)
        self.tent_turn = {}
        self.tent_crews = {}
        self.site_retry = {}
        self.starting_units_assigned = False
        self.siege_targets = {}
        self.siege_engaged_turn = None
        self.breached = False
        self.gate_health = {}  # targeted gate id -> last health seen
        self.gate_drop_turn = None
        self.crew_short = 0  # engineers a ram still needs beyond the free ones: recruited next turn
        self.crew_recruit_turn = -100

    def _sync_pools(self, own_units):
        soldiers = [u for u in own_units if u.get("type") not in
                    ("battering_ram", "catapult", "trebuchet", "siege_tower",
                     "portable_shield", "fire_ballista")]
        if not self.starting_units_assigned:
            self.pools["home_guard"].update(u["id"] for u in soldiers
                                            if "id" in u and u.get("type") not in ("lord", "engineer"))
            self.starting_units_assigned = True
        super()._sync_pools(soldiers)

    def _builder_step(self, game, state, keep):
        counts = {}
        for b in state.get("buildings", []):
            counts[b.get("type")] = counts.get(b.get("type"), 0) + 1
        pop = state.get("population", 8)
        housing = state.get("housing", 8)
        # Build one at a time so the next slice observes actual stock and workers.
        farms = counts.get("apple_orchard", 0) + counts.get("hunters_post", 0)
        plans = [("granary", 1, 5), ("woodcutter", 2, 3),
                 ("apple_orchard", 2 if farms < 2 else 0, 5),
                 ("hunters_post", 2 if farms < 2 else 0, 5),
                 ("hovel", min(4, counts.get("hovel", 0) + 1) if housing - pop <= 2 else 0, 6),
                 ("market", 1, 5), ("mercenary_post", 1, 10),
                 ("engineers_guild", 1, 10),
                 ("woodcutter", min(5, max(2, pop // 5)), 3),
                 ("apple_orchard", 6 if farms < min(6, max(2, pop // 4)) else 0, 5),
                 ("hunters_post", 6 if farms < min(6, max(2, pop // 4)) else 0, 5)]
        for kind, want, wood in plans:
            if (counts.get(kind, 0) >= want or state.get("stock", {}).get("wood", 0) < wood
                    or self.turn < self.site_retry.get(kind, 0)):
                continue
            if kind == "engineers_guild" and state.get("gold", 0) < self.RESERVE + 100:
                continue
            # Rate-limit every search, including sites that later fail to build.
            self.site_retry[kind] = self.turn + self.SITE_RETRY_TURNS
            try:
                near = (keep["x"] + 3, keep["y"] + 3) if keep else None
                sites = game.find_sites(kind, limit=1, near=near)
                if sites:
                    if self.order(game, "build", kind, sites[0]["x"], sites[0]["y"]) is not None:
                        return
            except CrusaderError:
                continue

    def _recruit_step(self, game, state):
        idle = state.get("idle_peasants", 0)
        buildings = {b.get("type") for b in state.get("buildings", [])}
        engines = {u.get("type") for u in self._own_units(state)}
        if not self.breached and {"battering_ram", "catapult"} <= engines:
            # Both engines stand, so the reserve has nothing left to pay for. Before the wave
            # leaves, spend it on assassins: an 18-unit wave reaches the lord and loses to his guard.
            gold = state.get("gold", 0)
            # Recruits show up a turn later: don't buy the same shortfall twice.
            short = self.crew_short if self.turn - self.crew_recruit_turn > 2 else 0
            plans = [("engineer", short, 30, "engineers_guild"),
                     ("assassin", self.ARMED_WAVE - len(self.pools["assault_wave"]), 60, "mercenary_post")]
        else:
            # Leave room for a tent queued in the same slice, as state is a snapshot.
            gold = max(0, state.get("gold", 0) - self.RESERVE - 150)
            plans = [("slinger", 6 - len(self.pools["home_guard"]), 12, "mercenary_post"),
                     ("engineer", 6 - len(self.pools["engineers"]), 30, "engineers_guild"),
                     ("assassin", 18 - len(self.pools["assault_wave"]), 60, "mercenary_post")]
        for kind, want, cost, building in plans:
            n = min(max(0, want), max(0, idle - 2), gold // cost, 10)
            if n and building in buildings:
                if self.order(game, "recruit", kind, n) is not None:
                    gold -= n * cost
                    idle -= n
                    if kind == "engineer":
                        self.crew_recruit_turn = self.turn

    def _crew_rams(self, game, rams, engineers):
        """Re-man rams short of crew with free engineers; return the rams that can take orders.

        A ram with no crew refuses every order, so it gets none until engineers reach it. Crew is
        all-or-nothing, so the engineers it still lacks are recruited (crew_short) when none are free.
        """
        walking = len(self.pools["engineers"] & self.tent_crews.get("battering_ram", set()))
        for ram in rams:
            if not isinstance(ram.get("crew"), int):
                continue  # crew unknown (grouped units): keep ordering it as before
            need = max(0, ram.get("max_crew", 4) - ram["crew"] - walking)
            chosen = engineers[:need]
            self.crew_short += need - len(chosen)
            if chosen and self.order(game, "man", chosen, ram["id"]) is not None:
                self.tent_crews.setdefault("battering_ram", set()).update(chosen)
                engineers = engineers[len(chosen):]
        return [u["id"] for u in rams if u.get("crew") != 0]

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
        gates = [b for b in enemy.get("buildings", []) if b.get("type") in
                 ("gatehouse", "gatehouse_turned", "large_gatehouse", "large_gatehouse_turned")]
        # Walls have no health value and are camera-scoped. Only infer damage
        # when the previously targeted tile is currently in view.
        rows = {y: (a, b) for y, a, b in (state.get("view") or {}).get("rows", [])}
        def visible(x, y):
            a, b = rows.get(y, (1, 0))
            return a <= x <= b

        if "walls" in enemy:
            wall_positions = {(w[0], w[1]) for w in walls}
            if any(visible(*target) and target not in wall_positions
                   for target in self.siege_targets.get("walls", set())):
                self.breached = True
        for gate_id, (x, y, _) in self.siege_targets.get("gates", {}).items():
            observed = next((b for b in enemy.get("buildings", []) if b.get("id") == gate_id), None)
            # Only a fallen gate counts: a damaged one still blocks the wave.
            if (visible(x, y) and observed is None) or (observed and observed.get("health") == 0):
                self.breached = True
            elif observed and isinstance(observed.get("health"), (int, float)):
                if observed["health"] < self.gate_health.get(gate_id, observed["health"]):
                    self.gate_drop_turn = self.turn
                self.gate_health[gate_id] = observed["health"]
        self.crew_short = 0
        # Keep walking crews distinct even when crewed engineers leave the unit list.
        for kind, crew in (("battering_ram", 4), ("catapult", 2)):
            engines = [u for u in own if u.get("type") == kind]
            if not engines and self.turn - self.tent_turn.get(kind, -100) >= 8:
                self.tent_crews.pop(kind, None)
            committed = set().union(*self.tent_crews.values()) if self.tent_crews else set()
            engineers = sorted(self.pools["engineers"] - committed)
            if not engines and walls and len(engineers) >= crew and state.get("gold", 0) >= self.RESERVE + 150:
                if self.turn - self.tent_turn.get(kind, -100) >= 8:
                    try:
                        sites = game.find_sites(kind, limit=1, near=(keep["x"] + 5, keep["y"] + 5))
                        chosen = engineers[:crew]
                        if sites and self.order(game, "build_siege", chosen, kind,
                                                sites[0]["x"], sites[0]["y"]) is not None:
                            self.tent_turn[kind] = self.turn
                            self.tent_crews[kind] = set(chosen)
                            break
                    except CrusaderError:
                        pass
            if engines and walls:
                ids = [u["id"] for u in engines]
                if kind == "battering_ram":
                    ids = self._crew_rams(game, engines, engineers)
                wall = min(walls, key=lambda w: _dist2(w[0], w[1], keep["x"], keep["y"]))
                if kind == "battering_ram" and gates:
                    gate = min(gates, key=lambda b: _dist2(b["x"], b["y"], engines[0]["x"], engines[0]["y"]))
                    if ids and self.order(game, "attack_building", ids, gate["id"]) is not None:
                        self.siege_targets.setdefault("gates", {}).setdefault(
                            gate["id"], (gate["x"], gate["y"], gate.get("health")))
                        if self.siege_engaged_turn is None:
                            self.siege_engaged_turn = self.turn
                elif kind == "catapult" and _dist2(engines[0]["x"], engines[0]["y"], wall[0], wall[1]) > 25 ** 2:
                    dx, dy = keep["x"] - wall[0], keep["y"] - wall[1]
                    distance = max(1, (dx * dx + dy * dy) ** 0.5)
                    x = max(0, min(399, round(wall[0] + 20 * dx / distance)))
                    y = max(0, min(399, round(wall[1] + 20 * dy / distance)))
                    self.order(game, "move", ids, x, y)
                else:
                    if ids and self.order(game, "attack_wall", ids, wall[0], wall[1]) is not None:
                        self.siege_targets.setdefault("walls", set()).add((wall[0], wall[1]))
                        if self.siege_engaged_turn is None:
                            self.siege_engaged_turn = self.turn
        if self.siege_engaged_turn is not None and not self.breached:
            held = self.turn - self.siege_engaged_turn
            if self.siege_targets.get("gates"):
                # Wait out the ram's walk, then hold while the gate's health keeps dropping.
                stalled = self.gate_drop_turn is not None and self.turn - self.gate_drop_turn >= self.GATE_STALL_TURNS
                self.breached = stalled or held >= self.GATE_HOLD_CAP
            else:  # no gatehouse to watch (Wolf): the #33 timer
                wait = self.SIEGE_ENGAGEMENT_TURNS
                if len(self.pools["assault_wave"]) < self.ARMED_WAVE and {"battering_ram", "catapult"} <= {u.get("type") for u in own}:
                    wait += self.ARMED_WAVE_WAIT  # the armed wave is still being bought: give it a bounded few turns to fill
                self.breached = held >= wait
        wave = sorted(self.pools["assault_wave"])
        if self.breached and wave:
            if lord:
                self.order(game, "attack", wave, lord["id"])
            elif dots:
                self.order(game, "move", wave, dots[0][0], dots[0][1])
