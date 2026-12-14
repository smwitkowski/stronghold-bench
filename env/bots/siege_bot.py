"""Conservative economy and mobile siege policy for CPU ladder experiments."""
import math

from crusader import CrusaderError

from .config import BotConfig
from .stronghold_bot import StrongholdBot, _dist2


SIEGE = BotConfig(name="siege", taxes_max=3, highest_popularity=75,
                  lowest_popularity=60, double_rations_food=100,
                  build_market=True, sell_surplus_wood=65, sell_surplus_stone=50,
                  def_unit="slinger", def_total=6, attack_unit="assassin",
                  attack_size=10, siege_engine="battering_ram", siege_engineers=6)


GATES = ("gatehouse", "gatehouse_turned", "large_gatehouse", "large_gatehouse_turned")
TOWERS = ("lookout_tower", "perimeter_tower", "defense_turret", "square_tower", "round_tower")
SHOOTERS = ("archer", "crossbowman", "arabian_archer", "slinger", "horse_archer", "fire_thrower")


def _number(value):
    """A usable int/float observation, else None (missing, None, bool or garbled)."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _health(value):
    """A usable health reading: a finite number >= 0, else None (also NaN, infinities, negatives)."""
    return value if _number(value) is not None and 0 <= value < math.inf else None  # exact for huge ints, unlike isfinite


def _tile(value):
    """A usable map coordinate: a finite number on the 400-tile map, else None (also NaN, infinities, 1e200)."""
    return value if _number(value) is not None and 0 <= value <= 399 else None


def _id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _wall(record):
    """A whole wall record: [x, y, owner, ...] with int coordinates and owner."""
    return isinstance(record, (list, tuple)) and len(record) >= 3 and all(_id(v) is not None for v in record[:3])


def _enemy_view(state):
    """(trusted, buildings, gates) from the enemy part of state(). Only a list of whole records
    (dicts with an int id) is trusted to show a building gone; gates need an id and coordinates."""
    enemy = state.get("enemy")
    raw = enemy.get("buildings") if isinstance(enemy, dict) else None
    buildings = [b for b in raw if isinstance(b, dict)] if isinstance(raw, list) else []
    trusted = isinstance(raw, list) and len(buildings) == len(raw) and all(_id(b.get("id")) is not None for b in buildings)
    gates = [b for b in buildings if b.get("type") in GATES and _id(b.get("id")) is not None
             and _number(b.get("x")) is not None and _number(b.get("y")) is not None]
    return trusted, buildings, gates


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
    # While held for a gate, the wave waits on the line from the gate to the keep, out of reach of the
    # gatehouse and of every enemy tower or ranged unit in view. On Saladin the walk from home took ~17
    # turns (~10 tiles a turn) and the gate fell ~20 turns before the match ended.
    # Staged from the first attack order (q17e), the wave walked beside the still-walking ram (slices 15-25) and
    # shifted its path in 3/3 seeds: its first damage came at 38/41/36 against 39/41/38 unstaged (q17d).
    # Staging now starts once a crewed ram is within STAGE_TRIGGER tiles of the gate, or the gate is seen losing
    # health, whichever comes first: slices 32/34/31 live on Saladin (q17f), 20 slices before each fall.
    # ponytail: STAGE_TRIGGER is calibrated on one map's three seeds; re-check it on any other gatehouse map.
    # SHOT_RANGE: an estimate, not a measured firing range: stationary wave units on Saladin lost hp up to 29.8 tiles
    # from the nearest enemy shooter (q17e/q17f traces). PACE_RANGE is #39's 25: the point #39 would have used sets
    # when a staging move may go out, so moves never outnumber #39's even though they go to the further point.
    SHOT_RANGE = 30
    PACE_RANGE = 25
    STAGE_STEP = 5       # candidate points every 5 tiles back from the gate
    STAGE_MAX = 60       # never further back than this (or the keep, if nearer)
    STAGE_RADIUS = 8     # a unit within this of the point is staged
    STAGE_RETRY = 4      # turns between re-issues to units standing away from the point
    STAGE_TRIGGER = 110  # start staging once a crewed ram is this close to the gate (v4: 30-tile point + 80)
    GROUP_SPREAD = 10    # a member of an 8x8-cell enemy group is within 7*sqrt(2) < 10 tiles of its centroid
    # Assassins beyond the old quota (spearmen no longer count while a gate is held) leave gold and idle peasants for
    # one whole ram crew (4 engineers at 30) on top of the reserve, so a later re-crew is bought as before.
    EXTRA_GOLD = RESERVE + 4 * 30
    EXTRA_IDLE = 2 + 4

    def __init__(self, player=1):
        super().__init__(SIEGE, player)
        self.tent_turn = {}
        self.tent_crews = {}
        self.site_retry = {}
        self.starting_units_assigned = False
        self.siege_targets = {}
        self.siege_engaged_turn = None
        self.breached = False
        # The gate the ram attacks now: {"id", "x", "y", "health", "drop", "readings", "seen"}; reset when it changes.
        self.gate_watch = None
        self.crew_bought = set()  # rams whose shortfall was already ordered: one purchase per ram, ever
        # Where #39 would hold the wave (PACE_RANGE): {"gate", "dist", "point", "turn" (last attempt), "seen"}.
        self.staging = None
        # When the held wave may start moving there: {"watch" (the gate_watch it belongs to), "health" (last usable
        # reading of the genuine gate), "due", "current" (the last turn with a genuine record), "dist" (the furthest
        # SHOT_RANGE staging distance so far)}.
        self.stage_go = None
        self.stage_sent = None  # the last staging move actually sent: {"point", "turn", "seen"}
        self.stage_owed = False  # a #39 staging move was held back and not yet made up
        self.extra_assassins = None  # (want, gold, idle) left by this turn's recruit step for after the other orders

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
        own = self._own_units(state)
        engines = {u.get("type") for u in own}
        if not self.breached and {"battering_ram", "catapult"} <= engines:
            # Both engines stand, so the reserve has nothing left to pay for. Before the wave
            # leaves, spend it on assassins: an 18-unit wave reaches the lord and loses to his guard.
            # (Extra assassins for a gate keep EXTRA_GOLD back for a later re-crew.)
            gold = state.get("gold", 0)
            # A ram short of crew gets its missing engineers once, whole (crew is all-or-nothing),
            # and only from gold above RESERVE, which stays for the assassins. Shortfalls come from
            # this turn's state, never from an older one.
            short = self._crew_shortfalls(state) if self._gate_map(state) else {}
            ram = next((r for r in sorted(short) if r not in self.crew_bought), None)
            armed, extra = len(self.pools["assault_wave"]), None
            if self.gate_watch:  # held for a gate: only assassins fill the quota, not the starting spearmen (q17f)
                assassins = {u["id"] for u in own if u.get("type") == "assassin" and _id(u.get("id")) is not None}
                # The old count (spearmen included) is bought as before; the rest waits for _buy_extra_assassins.
                extra = min(armed, self.ARMED_WAVE) - len(self.pools["assault_wave"] & assassins)
            plans = [("engineer", short.get(ram, 0), 30, "engineers_guild", self.RESERVE),
                     ("assassin", self.ARMED_WAVE - armed, 60, "mercenary_post", 0)]
        else:
            ram = extra = None
            # Leave room for a tent queued in the same slice, as state is a snapshot.
            gold = max(0, state.get("gold", 0) - self.RESERVE - 150)
            plans = [("slinger", 6 - len(self.pools["home_guard"]), 12, "mercenary_post", 0),
                     ("engineer", 6 - len(self.pools["engineers"]), 30, "engineers_guild", 0),
                     ("assassin", 18 - len(self.pools["assault_wave"]), 60, "mercenary_post", 0)]
        for kind, want, cost, building, keep_gold in plans:
            n = min(max(0, want), max(0, idle - 2), max(0, gold - keep_gold) // cost, 10)
            if keep_gold and n < want:
                continue  # a partial crew never boards: wait until the whole shortfall is affordable
            if n and building in buildings:
                if self.order(game, "recruit", kind, n) is not None:
                    gold -= n * cost
                    idle -= n
                    if keep_gold:
                        self.crew_bought.add(ram)  # set when ordered, not when the crew appears
        # The spearmen's places: bought after every other order this turn (_offense_step), never before them.
        self.extra_assassins = (extra, gold, idle) if extra and "mercenary_post" in buildings else None

    def _buy_extra_assassins(self, game):
        want, gold, idle = self.extra_assassins or (0, 0, 0)
        self.extra_assassins = None
        n = min(want, idle - self.EXTRA_IDLE, (gold - self.EXTRA_GOLD) // 60, 10)
        if n > 0:
            self.order(game, "recruit", "assassin", n)

    def _gate_map(self, state):
        """Re-crew only where there is a gate to break: one in view now, or one targeted before."""
        return bool(_enemy_view(state)[2] or self.siege_targets.get("gates"))

    def _crew_needs(self, rams):
        """[(ram, engineers it still needs beyond those walking to it)]; rams of unknown crew are skipped."""
        walking = len(self.pools["engineers"] & self.tent_crews.get("battering_ram", set()))
        return [(ram, max(0, int((_number(ram.get("max_crew")) or 4) - ram["crew"] - walking)))
                for ram in sorted(rams, key=lambda u: u.get("id", 0)) if _number(ram.get("crew")) is not None]

    def _crew_shortfalls(self, state):
        """Ram id -> engineers to recruit, given this turn's crews and free engineers."""
        committed = set().union(*self.tent_crews.values()) if self.tent_crews else set()
        free = len(self.pools["engineers"] - committed)
        short = {}
        for ram, need in self._crew_needs([u for u in self._own_units(state) if u.get("type") == "battering_ram"]):
            take = min(need, free)
            free -= take
            if need > take:
                short[ram["id"]] = need - take
        return short

    def _crew_rams(self, game, rams, engineers):
        """Re-man rams short of crew with free engineers; return the rams that can take orders.

        A ram with no crew refuses every order, so it gets none until engineers reach it. Crew is
        all-or-nothing, so the recruit step buys what free engineers can't cover, once per ram.
        """
        for ram, need in self._crew_needs(rams):
            chosen = engineers[:need]
            if chosen and self.order(game, "man", chosen, ram["id"]) is not None:
                self.tent_crews.setdefault("battering_ram", set()).update(chosen)
                engineers = engineers[len(chosen):]
        return [u["id"] for u in rams if u.get("crew") != 0]

    def _threats(self, state, buildings, reach):
        """[(x, y, reach)] for every enemy tower and ranged unit in view with a usable map position. A ranged
        group (the bridge groups enemies past the first 40 by 8x8 cell) is placed at its centroid, so its reach
        grows by GROUP_SPREAD unless it has exactly one member; a member is never further than that from it."""
        enemy = self._enemy(state)
        units = [u for part in (state.get("units"), enemy.get("units")) if isinstance(part, list) for u in part]
        groups = enemy.get("unit_groups") if isinstance(enemy.get("unit_groups"), list) else []
        found = [(b, 0) for b in buildings if b.get("type") in TOWERS]
        found += [(u, 0) for u in units if isinstance(u, dict) and u.get("type") in SHOOTERS
                  and u.get("owner") not in (None, 0, self.player)]
        found += [(g, 0 if _id(g.get("count")) == 1 else self.GROUP_SPREAD) for g in groups if isinstance(g, dict)
                  and g.get("type") in SHOOTERS and g.get("owner") not in (None, 0, self.player)]
        return [(t["x"], t["y"], reach + spread) for t, spread in found
                if _tile(t.get("x")) is not None and _tile(t.get("y")) is not None]

    def _stage_point(self, state, keep, buildings, reach, last):
        """(distance back from the watched gate toward the keep, point). Candidates run in STAGE_STEP steps from
        the last distance for this gate (never nearer, so a threat leaving the camera doesn't pull the wave in)
        to STAGE_MAX or the keep. The first one out of reach of the gate and every threat wins; if none is, the
        one with the most room to the nearest threat."""
        watch = self.gate_watch
        gx, gy = watch["x"], watch["y"]
        dx, dy = keep["x"] - gx, keep["y"] - gy
        length = max(1.0, (dx * dx + dy * dy) ** 0.5)

        def at(d):
            return (max(0, min(399, round(gx + d * dx / length))), max(0, min(399, round(gy + d * dy / length))))

        threats = [(gx, gy, reach)] + self._threats(state, buildings, reach)
        furthest = min(self.STAGE_MAX, length)
        candidates = [d for d in range(self.STAGE_STEP, int(furthest) + 1, self.STAGE_STEP) if d >= last]
        if not candidates or candidates[-1] < furthest:
            candidates.append(furthest)

        def room(d):  # how far the point is outside the nearest threat's reach (negative: inside it)
            x, y = at(d)
            return min(_dist2(x, y, tx, ty) ** 0.5 - reach for tx, ty, reach in threats)
        dist = next((d for d in candidates if room(d) > 0), None)
        if dist is None:
            dist = max(candidates, key=room)
        return dist, at(dist)

    def _track_gate(self, watch, buildings):
        """Every turn the wave is held for a gate, wave or not: read this turn's record of the watched gate.

        The staging start is latched per watch (a new target, even a former one, starts over). Only a genuine
        record counts: a gatehouse with the watched id at the position it was targeted at, both coordinates usable
        tiles. A usable health lower than this watch's last usable reading of such a record makes staging due.
        """
        go = self.stage_go if self.stage_go and self.stage_go["watch"] is watch else None
        if go is None:
            go = self.stage_go = {"watch": watch, "health": None, "due": False, "current": None, "dist": 0}
        record = next((b for b in buildings if _id(b.get("id")) == watch["id"]), None)
        if (record is None or record.get("type") not in GATES
                or _tile(record.get("x")) is None or _tile(record.get("y")) is None
                or record["x"] != watch["x"] or record["y"] != watch["y"]):
            return
        go["current"] = self.turn
        health = _health(record.get("health"))
        if health is not None:
            go["due"] = go["due"] or (go["health"] is not None and health < go["health"])
            go["health"] = health

    def _stage_wave(self, game, state, keep, wave, own, buildings):
        """Order the held wave toward the staging point for the gate the ram attacks now.

        #39 staged from the first ram order. Its bookkeeping (point, distance history, retry clock) still runs
        every turn, but moves go out only once staging is due: the gate dropped (_track_gate), or this turn's genuine
        gate record has a ram with a positive int crew within STAGE_TRIGGER tiles of it. Every move
        sent is either one #39 would send this turn or one making up a #39 move held back earlier (before the start,
        or by the retry spacing), so staging is never ordered more often than in #39. #39's schedule is worked out at
        its own 25-tile reach (PACE_RANGE); the moves go to the SHOT_RANGE point, which never moves nearer for this
        watch. A threat that pushes the SHOT_RANGE point back is acted on at #39's next attempt.
        A new point (first move, a new target, a threat pushing it back) gets the whole wave at once. At the same
        point only strays are re-ordered: units standing still (same position as last turn) away from the point,
        at least STAGE_RETRY turns after the last move actually sent there, refused or not. Walking units and units
        with no usable position are never strays. A turn whose order cap is spent sends nothing.
        Without a usable keep or gate position there is no staging.
        """
        watch = self.gate_watch
        if any(_tile(v) is None for v in (keep.get("x"), keep.get("y"), watch["x"], watch["y"])):
            return
        stage = self.staging if self.staging and self.staging["gate"] == watch["id"] else None
        go, sent = self.stage_go, self.stage_sent
        # #39's point (its 25-tile reach and history) paces the moves; they go to the SHOT_RANGE point, whose
        # distance history is kept every turn for this watch.
        dist39, point39 = self._stage_point(state, keep, buildings, self.PACE_RANGE, stage["dist"] if stage else 0)
        go["dist"], point = self._stage_point(state, keep, buildings, self.SHOT_RANGE, go["dist"])
        reach = self.STAGE_TRIGGER ** 2
        go["due"] = go["due"] or go["current"] == self.turn and any(
            _dist2(u["x"], u["y"], watch["x"], watch["y"]) <= reach for u in own
            if u.get("type") == "battering_ram" and _id(u.get("crew")) is not None and u["crew"] > 0
            and _tile(u.get("x")) is not None and _tile(u.get("y")) is not None)
        members = set(wave)
        seen = {u["id"]: (u["x"], u["y"]) for u in own if u.get("id") in members
                and _tile(u.get("x")) is not None and _tile(u.get("y")) is not None}

        def strays(before, target):
            return [i for i in wave if i in seen and seen[i] == before.get(i)
                    and _dist2(*seen[i], *target) > self.STAGE_RADIUS ** 2]
        # #39's attempt this turn, sent or not: it moves the shadow retry clock and keeps the distance history.
        if stage is None or stage["point"] != point39:
            ids = wave
        elif self.turn - stage["turn"] >= self.STAGE_RETRY:
            ids = strays(stage["seen"], point39)
        else:
            ids = []
        attempt = bool(ids) and self._orders_left > 0
        send = []
        if go["due"] and self._orders_left > 0 and (attempt or self.stage_owed):
            if sent is None or sent["point"] != point:
                send = wave
            elif self.turn - sent["turn"] >= self.STAGE_RETRY:
                send = strays(sent["seen"], point)
        if send:
            self.order(game, "move", send, *point)  # accepted or refused, this is the attempt the spacing counts
            self.stage_owed = self.stage_owed and attempt  # an off-schedule move makes up the held-back one
            sent = self.stage_sent = {"point": point, "turn": self.turn}
        elif attempt:
            self.stage_owed = True
        if attempt:
            stage = self.staging = {"gate": watch["id"], "dist": dist39, "point": point39, "turn": self.turn}
        if stage is not None:
            stage["seen"] = seen
        if sent is not None:
            sent["seen"] = seen

    @staticmethod
    def _enemy(state):
        enemy = state.get("enemy")
        return enemy if isinstance(enemy, dict) else {}

    def _offense_step(self, game, state, keep):
        self._offense(game, state, keep)
        self._buy_extra_assassins(game)  # last, from the order slots the siege orders left

    def _offense(self, game, state, keep):
        if state.get("peace_ticks_left", 0) > 0 or not keep:
            return
        own = self._own_units(state)
        enemies = [u for u in state.get("units", []) + self._enemy(state).get("units", [])
                   if u.get("owner") not in (None, 0, self.player)]
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
        lord = next ( (u for u in enemies if u.get("type") == "lord"), None)
        if not lord and dots:
            try:
                game.look(dots[0][0], dots[0][1])
                state = game.state()  # look changes the camera; it does not return observations
                enemies = state.get("units", []) + self._enemy(state).get("units", [])
                lord = next((u for u in enemies if u.get("owner") not in (None, 0, self.player)
                             and u.get("type") == "lord"), None)
            except CrusaderError:
                pass
        enemy = self._enemy(state)
        raw_walls = enemy.get("walls")
        records = [w for w in raw_walls if _wall(w)] if isinstance(raw_walls, list) else []
        walls = [w for w in records if w[2] not in (0, self.player)]
        # A missing or garbled list is no information: it never shows a gate or a wall gone.
        walls_trusted = isinstance(raw_walls, list) and len(records) == len(raw_walls)
        trusted, buildings, gates = _enemy_view(state)
        # Walls have no health value and are camera-scoped. Only infer damage
        # when the previously targeted tile is currently in view.
        rows = {r[0]: (r[1], r[2]) for r in ((state.get("view") or {}).get("rows") or [])
                if isinstance(r, (list, tuple)) and len(r) == 3}
        def visible(x, y):
            a, b = rows.get(y, (1, 0))
            return a <= x <= b

        if walls_trusted:
            wall_positions = {(w[0], w[1]) for w in walls}
            if any(visible(*target) and target not in wall_positions
                   for target in self.siege_targets.get("walls", set())):
                self.breached = True
        watch = self.gate_watch
        if watch:
            # Only the gate the ram attacks now can release the wave, and only once it has fallen:
            # gone from a trusted list with its tile in view, or at health 0. A damaged one still blocks.
            observed = next((b for b in buildings if _id(b.get("id")) == watch["id"]), None)
            health = _health(observed.get("health")) if observed else None
            if (trusted and observed is None and visible(watch["x"], watch["y"])) or health == 0:
                self.breached = True
            elif health is not None and watch["seen"] != self.turn:  # a usable reading; anything else is no information
                if watch["health"] is not None and health < watch["health"]:
                    watch["drop"], watch["readings"] = self.turn, 0
                elif watch["drop"] is not None:
                    watch["readings"] += 1
                watch["health"] = health
                watch["seen"] = self.turn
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
                if kind == "battering_ram" and self._gate_map(state):
                    ids = self._crew_rams(game, engines, engineers)  # no gatehouse (Wolf): #33 as is
                wall = min(walls, key=lambda w: _dist2(w[0], w[1], keep["x"], keep["y"]))
                if kind == "battering_ram" and gates:
                    gate = min(gates, key=lambda b: _dist2(b["x"], b["y"], engines[0]["x"], engines[0]["y"]))
                    if ids and self.order(game, "attack_building", ids, gate["id"]) is not None:
                        self.siege_targets.setdefault("gates", {}).setdefault(
                            gate["id"], (gate["x"], gate["y"], gate.get("health")))
                        if not self.gate_watch or self.gate_watch["id"] != gate["id"]:
                            # A new target: its progress starts from this reading; the cap keeps counting.
                            health = _health(gate.get("health"))
                            self.gate_watch = {"id": gate["id"], "x": gate["x"], "y": gate["y"], "health": health,
                                               "drop": None, "readings": 0,
                                               "seen": self.turn if health is not None else None}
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
            if self.gate_watch:
                # Wait out the ram's walk, then hold while the gate's health keeps dropping.
                # A stall needs GATE_STALL_TURNS usable readings after the last drop, none of them lower;
                # turns without a reading don't count, so only the cap releases a gate that is never read.
                stalled = self.gate_watch["drop"] is not None and self.gate_watch["readings"] >= self.GATE_STALL_TURNS
                self.breached = stalled or held >= self.GATE_HOLD_CAP
            else:  # no gatehouse to watch (Wolf): the #33 timer
                wait = self.SIEGE_ENGAGEMENT_TURNS
                if len(self.pools["assault_wave"]) < self.ARMED_WAVE and {"battering_ram", "catapult"} <= {u.get("type") for u in own}:
                    wait += self.ARMED_WAVE_WAIT  # the armed wave is still being bought: give it a bounded few turns to fill
                self.breached = held >= wait
        wave = sorted(self.pools["assault_wave"])
        if self.gate_watch and not self.breached:  # no gatehouse (Wolf): never reached
            self._track_gate(self.gate_watch, buildings)
        if self.gate_watch and not self.breached and wave:
            self._stage_wave(game, state, keep, wave, own, buildings)
        if self.breached and wave:
            if lord:
                self.order(game, "attack", wave, lord["id"])
            elif dots:
                self.order(game, "move", wave, dots[0][0], dots[0][1])
