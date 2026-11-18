"""SDK-only rush and economy-then-rush players for referee matches."""
import math

from crusader import CrusaderError


class RushBot:
    UNIT = "arabian_swordsman"
    COST = 80

    def __init__(self, player=1):
        self.turn = 0
        self.player = player
        self.accepted = 0
        self.refused = 0
        self.pending = []
        self.effective = {}
        self.execution_refused = {}

    def order(self, game, name, *args):
        try:
            value = getattr(game, name)(*args)
        except CrusaderError as exc:
            self.refused += 1
            print(f"player {self.player} {name} submission refused: {exc}")
            return None
        self.accepted += 1
        self.pending.append(name)
        return value

    def resolved(self, result):
        results = result.get("results")
        if not isinstance(results, list) or len(results) != len(self.pending):
            raise ValueError(f"player {self.player}: command/result count mismatch")
        for name, item in zip(self.pending, results):
            target = self.effective if item.get("ok") is True else self.execution_refused
            target[name] = target.get(name, 0) + 1
            if item.get("ok") is not True:
                print(f"player {self.player} {name} execution refused: {item.get('error')}")
        self.pending.clear()

    def step(self, game):
        try:
            state = game.state()
            buildings = state.get("buildings", [])
            if not any(b.get("type") == "mercenary_post" for b in buildings):
                lord = next((u for u in state.get("units", [])
                             if u.get("owner") == self.player and u.get("type") == "lord"), None)
                dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
                near = None
                if lord and dots:
                    enemy = min(dots, key=lambda d: (d[0] - lord["x"]) ** 2 + (d[1] - lord["y"]) ** 2)
                    away = 1 if lord["x"] >= enemy[0] else -1
                    near = (max(0, min(399, lord["x"] + 17 * away)), lord["y"])
                sites = (game.find_sites("mercenary_post", limit=1, near=near) if near
                         else game.find_sites("mercenary_post", limit=1))
                if sites:
                    site = sites[0]
                    self.order(game, "build", "mercenary_post", site["x"], site["y"])
            else:
                count = min(10, state.get("idle_peasants", 0), state.get("gold", 0) // self.COST)
                if count:
                    self.order(game, "recruit", self.UNIT, count)
            self.attack(game, state)
        finally:
            self.turn += 1

    def attack(self, game, state):
        units = [u["id"] for u in state.get("units", [])
                 if u.get("owner") == self.player and u.get("type") == self.UNIT]
        if not units:
            return
        visible = [u for u in state.get("units", []) if u.get("owner") not in (None, 0, self.player)]
        target = next((u for u in visible if u.get("type") == "lord"), None)
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
        if not target and dots:
            # Dots disclose only a coarse position. Looking at it may reveal the lord.
            x, y, _ = dots[self.turn % len(dots)]
            view = game.look(x, y)
            target = next((u for u in view.get("units", [])
                           if u.get("owner") not in (None, 0, self.player) and u.get("type") == "lord"), None)
        if target:
            self.order(game, "attack", units, target["id"])
        elif dots:
            x, y, _ = dots[self.turn % len(dots)]
            self.order(game, "move", units, x, y)


class RangedRushBot(RushBot):
    """Rush with Arabian archers instead of swordsmen."""
    UNIT = "arabian_archer"
    COST = 75


class NopBot(RushBot):
    """Leave the settlement untouched."""
    def step(self, game):
        self.turn += 1


class TurtleBot(RushBot):
    """Develop the economy without issuing military orders."""
    def step(self, game):
        try:
            if self.turn == 0:
                self.order(game, "set_tax", 1)
            elif self.turn == 1:
                self.order(game, "set_rations", "normal")
            else:
                building = ("woodcutter", "apple_orchard")[self.turn % 2]
                sites = game.find_sites(building, limit=1)
                if sites:
                    self.order(game, "build", building, sites[0]["x"], sites[0]["y"])
        finally:
            self.turn += 1


class EconomyBot(RushBot):
    """A short economy opening followed by the same rush."""
    def step(self, game):
        if self.turn >= 3:
            return super().step(game)
        try:
            game.state()
            if self.turn == 0:
                self.order(game, "set_tax", 1)
            elif self.turn == 1:
                self.order(game, "set_rations", "normal")
            else:
                sites = game.find_sites("woodcutter", limit=1)
                if sites:
                    self.order(game, "build", "woodcutter", sites[0]["x"], sites[0]["y"])
        finally:
            self.turn += 1


POLICIES = {"nop": NopBot, "turtle": TurtleBot, "economy": EconomyBot, "rush": RushBot, "ranged_rush": RangedRushBot}


class CastleBot(RushBot):
    """F1 turtle: a ring of stone wall round the keep, two lookout towers inside it, Arabian archers on the towers.

    The ring is a square R tiles out from the keep's middle; each side is laid as the runs of free map tiles on it
    (ascii_map '.' or ','), so buildings and rock leave gaps rather than refusing a whole side. No military orders
    beyond putting archers on the towers. walls/towers count the tiles and towers the game built (accepted results)."""
    R = 9

    def __init__(self, player=1):
        super().__init__(player)
        self.walls = 0  # wall tiles in lines the game built
        self.towers = 0
        self._wall_tiles = []

    def resolved(self, result):
        for name, item in zip(self.pending, result.get("results") or []):
            if item.get("ok") is True and name == "build_wall":
                self.walls += (item.get("result") or {}).get("tiles", 0)
        super().resolved(result)

    def step(self, game):
        try:
            state = game.state()
            own = [b for b in state.get("buildings", [])]
            keep = next((b for b in own if b.get("type") == "keep"), None)
            if keep is None:
                return
            cx, cy = keep["x"] + 3, keep["y"] + 3
            self.towers = sum(b.get("type") == "lookout_tower" for b in own)
            if self.turn == 0:
                self.ring(game, cx, cy)
            elif self.turn == 1:
                for dx, dy in ((-5, -5), (3, 3)):
                    sites = game.find_sites("lookout_tower", limit=1, near=(cx + dx, cy + dy))
                    if sites:
                        self.order(game, "build", "lookout_tower", sites[0]["x"], sites[0]["y"])
            elif not any(b.get("type") == "mercenary_post" for b in own):
                sites = game.find_sites("mercenary_post", limit=1, near=(cx, cy))
                if sites:
                    self.order(game, "build", "mercenary_post", sites[0]["x"], sites[0]["y"])
            else:
                archers = [u for u in state.get("units", []) if u.get("owner") == self.player
                           and u.get("type") == "arabian_archer"]
                if len(archers) < 8 and state.get("gold", 0) >= 75:
                    self.order(game, "recruit", "arabian_archer", min(8 - len(archers), state["gold"] // 75))
                towers = [b for b in own if b.get("type") == "lookout_tower"]
                if archers and towers and self.turn % 5 == 0:  # re-sent now and then: new archers join
                    for k, t in enumerate(towers):
                        ids = [a["id"] for a in archers[k::len(towers)]]
                        if ids:
                            self.order(game, "move", ids, t["x"] + 1, t["y"] + 1)
        finally:
            self.turn += 1

    def ring(self, game, cx, cy):
        r = self.R
        rows = game.map(cx - r, cy - r, cx + r, cy + r).splitlines()
        free = lambda x, y: rows[y - cy + r][x - cx + r] in ".,"
        sides = [[(x, cy - r) for x in range(cx - r, cx + r + 1)], [(x, cy + r) for x in range(cx - r, cx + r + 1)],
                 [(cx - r, y) for y in range(cy - r + 1, cy + r)], [(cx + r, y) for y in range(cy - r + 1, cy + r)]]
        for side in sides:
            run = []
            for p in side + [None]:
                if p is not None and free(*p):
                    run.append(p)
                    continue
                if len(run) >= 2:
                    self.order(game, "build_wall", *run[0], *run[-1])
                run = []


POLICIES["castle"] = CastleBot


class Castle2Bot(RushBot):
    """Build a rectangular stone enclosure around the keep, then defend it.

    The selected perimeter and gate footprint must be free on the visible map.
    The game diagnostic, not the planned geometry, decides whether it closed.
    """
    def __init__(self, player=1):
        super().__init__(player)
        self.walls = 0
        self.towers = 0
        self.gatehouses = 0
        self.ring_closed = False
        self.ring_baseline_open = None
        self.ring_done = False
        self.ring_inside = None
        self.ring_outside = None
        self._wall_tiles = []
        self._pending_lines = []
        self._plan = None
        self._phase = "stockpiles"
        self._stockpiles = 0
        self._stairs = False
        self._moved_ids = set()
        self.error = None

    def resolved(self, result):
        results = result.get("results")
        if not isinstance(results, list) or len(results) != len(self.pending):
            raise ValueError(f"player {self.player}: command/result count mismatch")
        lines = iter(self._pending_lines)
        for name, item in zip(self.pending, results):
            if name == "build_wall":
                line = next(lines)
                if line is not None and item.get("ok") is True:
                    n = (item.get("result") or {}).get("tiles", 0)
                    self.walls += n
                    self._wall_tiles.extend(line[:n])
            if item.get("ok") is not True:
                self.error = f"{name}: {item.get('error')}"
        self._pending_lines.clear()
        super().resolved(result)

    @staticmethod
    def _line(a, b):
        dx = (b[0] > a[0]) - (b[0] < a[0])
        dy = (b[1] > a[1]) - (b[1] < a[1])
        return [(a[0] + i * dx, a[1] + i * dy)
                for i in range(max(abs(b[0] - a[0]), abs(b[1] - a[1])) + 1)]

    def _wall(self, game, a, b, kind="wall"):
        before = len(self.pending)
        self.order(game, "build_wall", *a, *b, kind)
        if len(self.pending) > before:
            self._pending_lines.append(self._line(a, b) if kind == "wall" else None)
        else:
            self.error = "wall submission refused"

    def _plan_ring(self, game, keep):
        cx, cy = keep["x"] + 3, keep["y"] + 3
        x0, y0 = max(0, cx - 45), max(0, cy - 45)
        x1, y1 = min(399, cx + 45), min(399, cy + 45)
        rows = game.map(x0, y0, x1, y1).splitlines()
        placement = game._call("mvm_diagnostics", action="placement", building="gatehouse")
        home, enemy = placement["home"], placement["enemy"]
        def free(x, y):
            return (x0 <= x <= x1 and y0 <= y <= y1 and
                    (x-home[0])**2 + (y-home[1])**2 <= (x-enemy[0])**2 + (y-enemy[1])**2 and
                    rows[y-y0][x-x0] in ".,")
        # Choose a clear rectangle around the keep and a clear 5x5 gate footprint.
        for r in range(11, 41):
            left, right, top, bottom = cx-r, cx+r, cy-r, cy+r
            edge = (self._line((left, top), (right, top)) +
                    self._line((left, bottom), (right, bottom)) +
                    self._line((left, top+1), (left, bottom-1)) +
                    self._line((right, top+1), (right, bottom-1)))
            if not all(free(*p) for p in edge):
                continue
            if not all(free(left+1, y) for y in range(top+1, top+7)):
                continue
            for gx in range(cx-2, right-5):
                gy = bottom-2
                if not all(free(x, y) for x in range(gx, gx+5) for y in range(gy, gy+5)):
                    continue
                inside = next(((x, y) for y in range(cy-5, cy+6)
                               for x in range(cx-5, cx+6) if free(x, y)), None)
                outside = (left, top-1)
                if inside is None or not free(*outside):
                    continue
                towers = [(left+4, top-1), (right-6, top-1)]
                if not all(free(x, y) for tx, ty in towers
                           for x in range(tx, tx+3) for y in range(ty, ty+3)):
                    continue
                lines = [((left, top), (towers[0][0]-1, top)),
                         ((towers[0][0]+3, top), (towers[1][0]-1, top)),
                         ((towers[1][0]+3, top), (right, top)),
                         ((left, bottom), (gx-1, bottom)),
                         ((gx+5, bottom), (right, bottom)),
                         ((left, top+1), (left, bottom-1)),
                         ((right, top+1), (right, bottom-1))]
                self.ring_inside = dict(x=inside[0], y=inside[1])
                self.ring_outside = dict(x=outside[0], y=outside[1])
                return {"lines": lines, "gate": (gx, gy), "towers": towers, "bounds": (left, top, right, bottom)}
        return None

    def _build_near(self, game, building, near):
        sites = game.find_sites(building, limit=20, near=near)
        # Do not build over the planned boundary or its gate footprint.
        protected = set()
        if self._plan:
            for a, b in self._plan["lines"]:
                protected.update(self._line(a, b))
            gx, gy = self._plan["gate"]
            protected.update((x, y) for x in range(gx, gx+5) for y in range(gy, gy+5))
            for tx, ty in self._plan["towers"]:
                protected.update((x, y) for x in range(tx, tx+3) for y in range(ty, ty+3))
            left, top, _, _ = self._plan["bounds"]
            protected.update((left+1, y) for y in range(top+1, top+7))
        sizes = {"stockpile": 5, "market": 5, "lookout_tower": 3, "mercenary_post": 4}
        size = sizes[building]
        site = next((s for s in sites if not any((x, y) in protected
                     for x in range(s["x"], s["x"]+size)
                     for y in range(s["y"], s["y"]+size))), None)
        if site is None:
            self.error = f"no site for {building} away from ring"
            return False
        n = len(self.pending)
        self.order(game, "build", building, site["x"], site["y"])
        return len(self.pending) > n

    def step(self, game):
        try:
            state = game.state()
            own = state.get("buildings", [])
            keep = next((b for b in own if b.get("type") == "keep"), None)
            if keep is None or self.error:
                return
            center = (keep["x"] + 3, keep["y"] + 3)
            if self._phase == "plan":
                self._plan = self._plan_ring(game, keep)
                if not self._plan:
                    self.error = "no clear rectangular ring found"
                    return
                # Verify the samples start connected; this avoids treating terrain as a wall.
                probe = game._call("mvm_diagnostics", action="ring", inside=self.ring_inside,
                                   outside=self.ring_outside)
                self.ring_baseline_open = probe.get("ring_closed") is False
                if not self.ring_baseline_open:
                    self.error = "ring samples are not connected before construction"
                    return
                self._phase = "stone"
            if self._phase == "stockpiles":
                if self._stockpiles < 3:
                    piles = [b for b in own if b.get("type") == "stockpile"]
                    if piles and self._build_near(game, "stockpile", (piles[-1]["x"], piles[-1]["y"])):
                        self._stockpiles += 1
                    return
                self._phase = "market"
            if self._phase == "market":
                if not any(b.get("type") == "market" for b in own):
                    self._build_near(game, "market", center)
                    return
                self._phase = "plan"
                return
            if self._phase == "stone":
                needed = (sum(len(self._line(*line)) for line in self._plan["lines"]) + 1) // 2 + 35
                have = state.get("stock", {}).get("stone", 0)
                if have < needed:
                    amount = min(500, ((needed-have+4)//5)*5, (state.get("gold", 0)//70)*5)
                    if amount < 5:
                        self.error = "insufficient gold for ring stone"
                        return
                    self.order(game, "trade", "stone", amount)
                    return
                self._phase = "gate"
            if self._phase == "gate":
                self.order(game, "build", "gatehouse", *self._plan["gate"])
                self._phase = "towers"
                return
            if self._phase == "towers":
                for tx, ty in self._plan["towers"]:
                    if not any(b.get("type") == "lookout_tower" and
                               (b["x"], b["y"]) == (tx, ty) for b in own):
                        self.order(game, "build", "lookout_tower", tx, ty)
                        return
                self.towers = len(self._plan["towers"])
                self._phase = "walls"
            if self._phase == "walls":
                for a, b in self._plan["lines"]:
                    self._wall(game, a, b)
                self._phase = "close"
                return
            if self._phase == "close":
                gx, gy = self._plan["gate"]
                gate = next((b for b in own if b.get("type") in ("gatehouse", "gatehouse_turned")
                             and (b["x"], b["y"]) == (gx, gy)), None)
                if gate is None:
                    self.error = "gatehouse not built"
                    return
                self.gatehouses = 1
                self.order(game, "set_gate", gate["id"], False)
                self._phase = "diagnose"
                return
            if self._phase == "diagnose":
                self.ring_done = True
                answer = game._call("mvm_diagnostics", action="ring", inside=self.ring_inside,
                                    outside=self.ring_outside)
                self.ring_closed = answer.get("ring_closed") is True
                self._phase = "defend"
            if self._phase == "defend":
                # A six-tile stair starts adjacent to a wall and leads inward.
                left, top, right, bottom = self._plan["bounds"]
                if not self._stairs:
                    self._wall(game, (left+1, top+1), (left+1, top+6), "stairs")
                    self._stairs = True
                    return
                towers = [b for b in own if b.get("type") == "lookout_tower"]
                self.towers = len(towers)
                if not any(b.get("type") == "mercenary_post" for b in own):
                    self._build_near(game, "mercenary_post", center)
                    return
                archers = [u for u in state.get("units", []) if u.get("type") == "arabian_archer"
                           and u.get("owner") == self.player]
                if len(archers) < 8 and state.get("gold", 0) >= 75:
                    count = min(8-len(archers), state["gold"]//75, state.get("idle_peasants", 0))
                    if count:
                        self.order(game, "recruit", "arabian_archer", count)
                unmoved = [a for a in archers if a["id"] not in self._moved_ids]
                for k, tower in enumerate(towers):
                    target = {"x": tower["x"]+1, "y": tower["y"]+1}
                    ids = []
                    for archer in unmoved[k::len(towers)]:
                        start = {"x": archer["x"], "y": archer["y"]}
                        answer = game._call("mvm_diagnostics", action="path", inside=start, outside=target)
                        if answer.get("reachable") is True:
                            ids.append(archer["id"])
                    if ids:
                        n = len(self.pending)
                        self.order(game, "move", ids, target["x"], target["y"])
                        if len(self.pending) > n:
                            self._moved_ids.update(ids)
        except CrusaderError as exc:
            self.error = str(exc)
        finally:
            self.turn += 1


POLICIES["castle2"] = Castle2Bot


class SiegeBot(RushBot):
    """Build crewed catapults and attack walls visible through the seat's camera."""
    def __init__(self, player=1):
        super().__init__(player)
        self.engines = 0
        self.engines_fired = 0
        self._seen_engines = set()
        self._fired = set()
        self._ammo = {}
        self._builders = set()
        self._pending_builders = None
        self._wall_target = None
        self._building_target = None
        self._breached = False
        self._breach_position = None
        self._enemy_position = None
        self._engine_orders = {}

    def resolved(self, result):
        results = result.get("results")
        if isinstance(results, list) and len(results) == len(self.pending):
            for name, item in zip(self.pending, results):
                if name == "build_siege" and item.get("ok") is not True:
                    self._builders.difference_update(self._pending_builders or ())
                if name in ("attack_wall", "attack_building", "move") and item.get("ok") is not True:
                    self._engine_orders.clear()
        self._pending_builders = None
        super().resolved(result)

    def step(self, game):
        try:
            state = game.state()
            own = state.get("buildings", [])
            keep = next((b for b in own if b.get("type") == "keep"), None)
            if not keep:
                return
            units = [u for u in state.get("units", []) if u.get("owner") == self.player]
            engines = [u for u in units if u.get("type") == "catapult"]
            for engine in engines:
                ident, ammo = engine["id"], engine.get("ammo")
                self._seen_engines.add(ident)
                if isinstance(ammo, int):
                    if ident in self._ammo and ammo < self._ammo[ident]:
                        self._fired.add(ident)
                    self._ammo[ident] = ammo
            self.engines = len(self._seen_engines)
            self.engines_fired = len(self._fired)
            dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
            if dots:
                self._enemy_position = min(dots, key=lambda d: (d[0]-keep["x"])**2 + (d[1]-keep["y"])**2)[:2]
            view_target = self._wall_target or (self._building_target[1:] if self._building_target else None) or self._enemy_position
            if view_target:
                game.look(*view_target)
                state = game.state()
            enemy = state.get("enemy", {})
            walls = [w for w in enemy.get("walls", []) if len(w) >= 4 and w[3] == "wall"]
            if self._building_target and not any(b.get("id") == self._building_target[0]
                                                 for b in enemy.get("buildings", [])):
                self._breached = True
                self._breach_position = self._building_target[1:]
                self._building_target = None
            if self._wall_target and not any((w[0], w[1]) == self._wall_target for w in walls):
                # The camera is centered on the tile, so its disappearance is visible.
                self._breached = True
                self._breach_position = self._wall_target
                self._wall_target = None
            if self.turn == 0:
                self.order(game, "set_tax", 1)
            guild = any(b.get("type") == "engineers_guild" for b in own)
            if not guild:
                sites = game.find_sites("engineers_guild", limit=1)
                if sites:
                    self.order(game, "build", "engineers_guild", sites[0]["x"], sites[0]["y"])
            else:
                engineers = [u for u in units if u.get("type") == "engineer" and u["id"] not in self._builders]
                if len(self._builders) < 4 and len(engineers) < 2:
                    count = min(2-len(engineers), state.get("idle_peasants", 0))
                    if count:
                        self.order(game, "recruit", "engineer", count)
                if len(self._builders) < 4 and len(engineers) >= 2 and state.get("gold", 0) >= 150:
                    # Find sites near the front; the referee validates the full footprint's half.
                    if self._enemy_position:
                        near = ((2 * keep["x"] + self._enemy_position[0]) // 3,
                                (2 * keep["y"] + self._enemy_position[1]) // 3)
                    else:
                        near = (keep["x"], keep["y"])
                    sites = game.find_sites("catapult", limit=1, near=near)
                    if sites:
                        ids = [u["id"] for u in engineers[:2]]
                        n = len(self.pending)
                        self.order(game, "build_siege", ids, "catapult", sites[0]["x"], sites[0]["y"])
                        if len(self.pending) > n:
                            self._builders.update(ids)
                            self._pending_builders = ids
            if engines:
                empty = [engine for engine in engines if engine.get("ammo") == 0]
                stone = state.get("stock", {}).get("stone", 0)
                for engine in empty[:stone // 10]:
                    self.order(game, "buy_ammo", engine["id"])
                if empty and stone < 10:
                    if any(b.get("type") == "market" for b in own):
                        self.order(game, "trade", "stone", 10)
                    else:
                        sites = game.find_sites("market", limit=1)
                        if sites:
                            self.order(game, "build", "market", sites[0]["x"], sites[0]["y"])
                buildings = [b for b in enemy.get("buildings", []) if b.get("type") in
                             ("gatehouse", "gatehouse_turned", "lookout_tower")]
                distance_to_engines = lambda x, y: min(
                    ((x - e["x"]) ** 2 + (y - e["y"]) ** 2) ** 0.5 for e in engines)
                wall = min(walls, key=lambda w: distance_to_engines(w[0], w[1]), default=None)
                building = min(buildings, key=lambda b: distance_to_engines(b["x"], b["y"]), default=None)
                # Avoid changing targets for small changes in relative distance while moving.
                prior_wall = next((w for w in walls if (w[0], w[1]) == self._wall_target), None)
                if prior_wall and distance_to_engines(*prior_wall[:2]) <= distance_to_engines(*wall[:2]) + 3:
                    wall = prior_wall
                prior_building = next((b for b in buildings if self._building_target
                                       and b["id"] == self._building_target[0]), None)
                if prior_building and distance_to_engines(prior_building["x"], prior_building["y"]) <= (
                        distance_to_engines(building["x"], building["y"]) + 3):
                    building = prior_building
                if building and (not wall or distance_to_engines(building["x"], building["y"])
                                 <= distance_to_engines(wall[0], wall[1]) + 10):
                    self._wall_target = None
                    self._building_target = ((building["id"], building["x"], building["y"])
                                             if building.get("type") in ("gatehouse", "gatehouse_turned")
                                             else None)
                    position = (building["x"], building["y"])
                    attack = ("attack_building", building["id"])
                elif wall:
                    self._building_target = None
                    self._wall_target = (wall[0], wall[1])
                    position = self._wall_target
                    attack = ("attack_wall", *position)
                else:
                    position = self._enemy_position
                    attack = None
                if position:
                    for engine in engines:
                        dx, dy = position[0] - engine["x"], position[1] - engine["y"]
                        distance = (dx * dx + dy * dy) ** 0.5
                        ident = engine["id"]
                        current = (engine["x"], engine["y"])
                        previous = self._engine_orders.get(ident)
                        if attack and distance <= 27:
                            if not previous or previous[0] != attack:
                                n = len(self.pending)
                                self.order(game, attack[0], [ident], *attack[1:])
                                if len(self.pending) > n:
                                    self._engine_orders[ident] = (attack, current, self.turn)
                        elif distance:
                            intent = ("move", *position)
                            if (not previous or previous[0] != intent or
                                    (previous[1] == current and self.turn - previous[2] >= 3)):
                                if walls:
                                    cx = sum(w[0] for w in walls) / len(walls)
                                    cy = sum(w[1] for w in walls) / len(walls)
                                    bounds = (min(w[0] for w in walls), min(w[1] for w in walls),
                                              max(w[0] for w in walls), max(w[1] for w in walls))
                                else:
                                    enemy_keep = next((b for b in enemy.get("buildings", [])
                                                       if b.get("type") == "keep"), None)
                                    cx = enemy_keep["x"] if enemy_keep else position[0]
                                    cy = enemy_keep["y"] if enemy_keep else position[1]
                                    bounds = None
                                vx, vy = position[0] - cx, position[1] - cy
                                length = (vx * vx + vy * vy) ** 0.5
                                if not length:
                                    vx, vy, length = -dx, -dy, distance
                                vx, vy = vx / length, vy / length
                                # Rotate toward the engine when the direct outward point is blocked.
                                side = 1 if vx * (-dy) - vy * (-dx) >= 0 else -1
                                directions = [(vx, vy)]
                                for angle in (30, 60, 90):
                                    a = math.radians(angle * side)
                                    directions.append((vx * math.cos(a) - vy * math.sin(a),
                                                       vx * math.sin(a) + vy * math.cos(a)))
                                destination = None
                                for ux, uy in directions:
                                    for radius in (22, 18):
                                        x = round(position[0] + radius * ux)
                                        y = round(position[1] + radius * uy)
                                        if not (0 <= x < 400 and 0 <= y < 400):
                                            continue
                                        if bounds and bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]:
                                            continue
                                        if game.map(x, y, x, y).strip() not in (".", ",", "f"):
                                            continue
                                        destination = (x, y)
                                        break
                                    if destination:
                                        break
                                if destination:
                                    n = len(self.pending)
                                    self.order(game, "move", [ident], *destination)
                                    if len(self.pending) > n:
                                        self._engine_orders[ident] = (intent, current, self.turn)
                            else:
                                self._engine_orders[ident] = (intent, current, previous[2])
            if self._breached:
                if not any(b.get("type") == "mercenary_post" for b in own):
                    sites = game.find_sites("mercenary_post", limit=1)
                    if sites:
                        self.order(game, "build", "mercenary_post", sites[0]["x"], sites[0]["y"])
                else:
                    count = min(10, state.get("idle_peasants", 0), state.get("gold", 0)//80)
                    if count:
                        self.order(game, "recruit", "arabian_swordsman", count)
                    swordsmen = [u["id"] for u in units if u.get("type") == "arabian_swordsman"]
                    if swordsmen and self._breach_position:
                        if any((u["x"]-self._breach_position[0])**2 + (u["y"]-self._breach_position[1])**2 <= 25
                               for u in units if u["id"] in swordsmen):
                            self.attack(game, state)
                        else:
                            self.order(game, "move", swordsmen, *self._breach_position)
        finally:
            self.turn += 1


POLICIES["siege"] = SiegeBot


class AssaultBot(RushBot):
    """RushBot that breaks into a walled keep, as a player does. When its army is stuck (standing still or next to the
    enemy lord, and the lord takes no damage, for STALL_TICKS game ticks) it orders ONE attack on the enemy wall tile nearest the
    army and leaves the soldiers hacking until that tile is gone or GIVE_UP_TICKS pass, then goes back to the lord.

    Measured live (tools/mvm_wall_probe.py, 2026-11-12): 26 Arabian swordsmen ordered once at a castle2 wall tile
    knock down all 13 wall tiles near it, the target about 3,000 ticks after the order; the same army with no order
    leaves them standing. Three things kept earlier versions out: the view's enemy walls also list the keep's and the
    starting stockpiles' tiles (logic 0x2 / building tiles), which a wall attack does not break, so tiles inside an
    enemy keep or stockpile footprint are skipped; re-ordering every turn resets the attack; and turns shrink to 25
    ticks in a fight, so the wait is counted in game ticks, not turns. RushBot itself stays unchanged."""
    STALL_TICKS, NEAR, INSIDE, GIVE_UP_TICKS = 1600, 25, 10, 6000
    # footprints (tiles) whose own wall tiles a wall attack does not break: the keep compound, towers, gatehouses
    COMPOUND = {"keep": 7, "stockpile": 5, "lookout_tower": 3, "perimeter_tower": 4, "defense_turret": 5,
                "square_tower": 6, "round_tower": 6, "gatehouse": 5, "gatehouse_turned": 5, "large_gatehouse": 7,
                "large_gatehouse_turned": 7}

    def __init__(self, player=1):
        super().__init__(player)
        self.lord_hp, self.stalled, self.army_at, self.stall_since = None, 0, None, None
        self.wall, self.since, self.breaches, self.tried = None, None, 0, set()

    def attack(self, game, state):
        units = [u for u in state.get("units", [])
                 if u.get("owner") == self.player and u.get("type") == "arabian_swordsman"]
        if not units:
            return
        ids = [u["id"] for u in units]
        tick = state.get("tick", 0)
        if self.wall:  # an attack on a wall tile is under way: leave it alone until the tile falls
            game.look(*self.wall)
            standing = any((w[0], w[1]) == self.wall for w in game.state().get("enemy", {}).get("walls", []))
            if __import__("os").environ.get("MVM_BOT_DEBUG"):
                print(f"assault p{self.player} t{self.turn} tick {tick} breach {self.wall} standing {standing}", flush=True)
            if standing and tick - self.since < self.GIVE_UP_TICKS:
                return
            if standing:
                self.tried.add(self.wall)
            self.wall, self.stalled, self.lord_hp, self.army_at, self.stall_since = None, 0, None, None, None
        view = state
        target = next((u for u in view.get("units", []) if u.get("owner") not in (None, 0, self.player)
                       and u.get("type") == "lord"), None)
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
        if not target and dots:
            x, y, _ = dots[self.turn % len(dots)]
            game.look(x, y)
            view = game.state()
            target = next((u for u in view.get("units", []) if u.get("owner") not in (None, 0, self.player)
                           and u.get("type") == "lord"), None)
        if not target:
            if dots:
                x, y, _ = dots[self.turn % len(dots)]
                self.order(game, "move", ids, x, y)
            return
        cx = sorted(u["x"] for u in units)[len(units) // 2]
        cy = sorted(u["y"] for u in units)[len(units) // 2]
        held = self.army_at is not None and abs(cx - self.army_at[0]) + abs(cy - self.army_at[1]) <= 2
        gap = abs(cx - target["x"]) + abs(cy - target["y"])
        near = held or gap <= self.NEAR
        self.army_at = (cx, cy)
        hp = target.get("health")
        progress = self.lord_hp is None or hp is None or hp < self.lord_hp
        self.lord_hp = hp
        # stalled = game ticks since the lord last lost health while the army was stuck (turns shrink in a fight);
        # inside the walls (within INSIDE tiles of the lord) the army keeps climbing to him and never turns to walls
        if progress or not near or gap <= self.INSIDE:
            self.stall_since = None
        elif self.stall_since is None:
            self.stall_since = tick
        self.stalled = 0 if self.stall_since is None else tick - self.stall_since
        if __import__("os").environ.get("MVM_BOT_DEBUG"):
            print(f"assault p{self.player} t{self.turn} tick {tick} lord {target['x']},{target['y']} hp {hp} "
                  f"army {cx},{cy} stalled {self.stalled}", flush=True)
        if self.stalled >= self.STALL_TICKS:
            game.look(cx, cy)  # the wall in the army's way, which may be far from the lord
            enemy = game.state().get("enemy", {})
            boxes = [(b["x"], b["y"], self.COMPOUND[b["type"]]) for b in enemy.get("buildings", [])
                     if b.get("type") in self.COMPOUND]
            walls = [(w[0], w[1]) for w in enemy.get("walls", []) if len(w) >= 4 and w[3] == "wall"
                     and (w[0], w[1]) not in self.tried
                     and not any(bx <= w[0] < bx + n and by <= w[1] < by + n for bx, by, n in boxes)]
            if walls:
                w = min(walls, key=lambda o: (o[0] - cx) ** 2 + (o[1] - cy) ** 2)
                n = len(self.pending)
                self.order(game, "attack_wall", ids, *w)
                if len(self.pending) > n:
                    self.wall, self.since, self.breaches = w, tick, self.breaches + 1
                return
        self.order(game, "attack", ids, target["id"])


POLICIES["assault"] = AssaultBot


class Rush2Bot(AssaultBot):
    """Rush toward a reachable staging tile, then breach a blocking wall."""

    def _decision(self, text, army, lord=None, tile=None):
        if __import__("os").environ.get("MVM_BOT_DEBUG"):
            print(f"rush2 p{self.player} t{self.turn} phase={text} army={army} lord={lord} tile={tile}",
                  flush=True)

    @staticmethod
    def _reachable(game, army, target, buildings):
        from collections import deque

        rows = game.map().splitlines()
        free = {(x, y) for y, row in enumerate(rows) for x, cell in enumerate(row)
                if cell in ".,"}
        if not free:
            return False, None
        # A median on a building can be closest to an isolated pocket. Try
        # nearby open ground only in that case; a walkable median stays on its
        # own side of any wall.
        if army in free:
            seen = {army}
        else:
            seen = {(x, y) for x in range(army[0] - 5, army[0] + 6)
                    for y in range(army[1] - 5, army[1] + 6) if (x, y) in free}
            if not seen:
                seen = {min(free, key=lambda p: ((p[0]-army[0])**2 + (p[1]-army[1])**2, p))}
        queue = deque(sorted(seen))
        while queue:
            x, y = queue.popleft()
            for point in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if point in free and point not in seen:
                    seen.add(point)
                    queue.append(point)
        tx, ty = target["x"], target["y"]
        keep = next((b for b in buildings if b.get("type") == "keep" and
                     b["x"] <= tx < b["x"] + 7 and b["y"] <= ty < b["y"] + 7), None)
        if keep:
            x, y = keep["x"], keep["y"]
            approach = {(a, b) for a in range(x-1, x+8) for b in range(y-1, y+8)
                        if a in (x-1, x+7) or b in (y-1, y+7)}
        else:
            approach = {(tx+dx, ty+dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        staging = min(seen, key=lambda p: ((p[0]-tx)**2 + (p[1]-ty)**2,
                                          (p[0]-army[0])**2 + (p[1]-army[1])**2, p))
        return bool(seen & approach), staging

    def attack(self, game, state):
        units = [u for u in state.get("units", [])
                 if u.get("owner") == self.player and u.get("type") == self.UNIT]
        if not units:
            return
        cx = sorted(u["x"] for u in units)[len(units)//2]
        cy = sorted(u["y"] for u in units)[len(units)//2]
        army = (cx, cy)
        visible_lord = next((u for u in state.get("units", []) if u.get("owner") not in (None, 0, self.player)
                             and u.get("type") == "lord"), None)
        lord = (visible_lord["x"], visible_lord["y"]) if visible_lord else None
        peace = state.get("peace_ticks_left")
        if peace > 0 if peace is not None else state.get("tick", 0) < 4800:
            self._decision("peace rush", army, lord)
            return RushBot.attack(self, game, state)
        ids = [u["id"] for u in units]
        tick = state.get("tick", 0)
        if self.wall:
            game.look(*self.wall)
            standing = any(tuple(w[:2]) == self.wall for w in game.state().get("enemy", {}).get("walls", []))
            if standing and tick - self.since < self.GIVE_UP_TICKS:
                self._decision("waiting for wall", army, lord, self.wall)
                return
            if standing:
                self.tried.add(self.wall)
            self.wall, self.stall_since, self.lord_hp, self.army_at = None, None, None, None
        target = next ( (u for u in state.get("units", []) if u.get("owner") not in (None, 0, self.player)
                         and u.get("type") == "lord"), None)
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
        if target:
            game.look(target["x"], target["y"])
        elif dots:
            game.look(*dots[self.turn % len(dots)][:2])
        if target or dots:
            view = game.state()
            target = next((u for u in view.get("units", []) if u.get("owner") not in (None, 0, self.player)
                           and u.get("type") == "lord"), None)
        else:
            view = state
        if not target:
            dest = dots[self.turn % len(dots)][:2] if dots else (cx, cy)
            self._decision("search move", army, lord, dest)
            self.order(game, "move", ids, *dest)
            return
        reachable, staging = self._reachable(game, (cx, cy), target, view.get("enemy", {}).get("buildings", []))
        lord = (target["x"], target["y"])
        gap = abs(cx-target["x"]) + abs(cy-target["y"])
        held = self.army_at is not None and abs(cx-self.army_at[0]) + abs(cy-self.army_at[1]) <= 2
        self.army_at = (cx, cy)
        hp = target.get("health")
        progress = self.lord_hp is None or hp is None or hp < self.lord_hp
        self.lord_hp = hp
        arrived = staging is not None and abs(cx-staging[0]) + abs(cy-staging[1]) <= 4
        if reachable or progress or (not held and not arrived and gap > self.NEAR):
            self.stall_since = None
        elif self.stall_since is None:
            self.stall_since = tick
        self.stalled = 0 if self.stall_since is None else tick - self.stall_since
        if not reachable and (gap <= self.NEAR or arrived) and self.stalled >= self.STALL_TICKS:
            def visible_walls():
                enemy = game.state().get("enemy", {})
                boxes = [(b["x"], b["y"], self.COMPOUND[b["type"]]) for b in enemy.get("buildings", [])
                         if b.get("type") in self.COMPOUND]
                return [(w[0], w[1]) for w in enemy.get("walls", []) if len(w) >= 4 and w[3] == "wall"
                        and (w[0], w[1]) not in self.tried
                        and not any(bx <= w[0] < bx+n and by <= w[1] < by+n for bx, by, n in boxes)]

            game.look(cx, cy)
            walls = visible_walls()
            if not walls:
                game.look((cx + target["x"]) // 2, (cy + target["y"]) // 2)
                walls = visible_walls()
            if walls:
                wall = min(walls, key=lambda p: (p[0]-cx)**2 + (p[1]-cy)**2)
                before = len(self.pending)
                self.order(game, "attack_wall", ids, *wall)
                if len(self.pending) > before:
                    self.wall, self.since, self.breaches = wall, tick, self.breaches + 1
                self._decision("attack wall", army, lord, wall)
                return
        if not reachable and gap > self.NEAR and staging:
            self._decision("stage", army, lord, staging)
            self.order(game, "move", ids, *staging)
            return
        game.look(target["x"], target["y"])
        self._decision("attack lord", army, lord, staging)
        self.order(game, "attack", ids, target["id"])


POLICIES["rush2"] = Rush2Bot

class Rush3Bot(Rush2Bot):
    """Breach on arrival while keeping a persistent guard at the home lord."""

    GUARD = 8

    def __init__(self, player=1):
        super().__init__(player)
        self.guard_ids = set()
        self._guard_initialized = False
        self._guard_median = None
        self._army_count = 0
        self._arrived = False
        self._tick = 0
        self._home_defense = False
        self._marching = False

    @staticmethod
    def _median(units):
        if not units:
            return None
        n = len(units) // 2
        return (sorted(u["x"] for u in units)[n], sorted(u["y"] for u in units)[n])

    def _decision(self, text, army, lord=None, tile=None):
        if __import__("os").environ.get("MVM_BOT_DEBUG"):
            print(f"rush3 p{self.player} t{self.turn} tick {self._tick} phase={text} army={army} "
                  f"n={self._army_count} guard={len(self.guard_ids)} "
                  f"guard_med={self._guard_median} lord={lord} tile={tile}", flush=True)

    def order(self, game, name, *args):
        if self._marching and self._home_defense and name == "attack":
            return None
        return super().order(game, name, *args)

    def _guard(self, game, units, lord):
        living = {u["id"] for u in units}
        self.guard_ids.intersection_update(living)
        if not lord:
            self._guard_median = self._median([u for u in units if u["id"] in self.guard_ids])
            return
        home = (lord["x"], lord["y"])
        distance = lambda u: abs(u["x"] - home[0]) + abs(u["y"] - home[1])
        candidates = sorted((u for u in units if u["id"] not in self.guard_ids
                             and (not self._guard_initialized or distance(u) <= 15)),
                            key=lambda u: (distance(u), u["id"]))
        self.guard_ids.update(u["id"] for u in candidates[:self.GUARD-len(self.guard_ids)])
        self._guard_initialized = True
        guards = [u for u in units if u["id"] in self.guard_ids]
        self._guard_median = self._median(guards)
        game.look(*home)
        view = game.state()
        enemies = [u for u in view.get("units", []) if u.get("owner") not in (None, 0, self.player)
                   and abs(u["x"] - home[0]) + abs(u["y"] - home[1]) <= 20]
        if not guards:
            return False
        if enemies:
            target = min(enemies, key=lambda u: (distance(u), u["id"]))
            game.look(target["x"], target["y"])
            self.order(game, "attack", [u["id"] for u in guards], target["id"])
            return True
        elif (abs(self._guard_median[0] - home[0]) + abs(self._guard_median[1] - home[1]) > 6):
            self.order(game, "move", [u["id"] for u in guards], *home)

    def _reachable(self, game, army, target, buildings):
        reachable, staging = super()._reachable(game, army, target, buildings)
        gap = abs(army[0] - target["x"]) + abs(army[1] - target["y"])
        arrived = staging is not None and abs(army[0] - staging[0]) + abs(army[1] - staging[1]) <= 4
        at_wall = not reachable and (gap <= self.NEAR or arrived)
        if at_wall and not self._arrived:
            self._decision("arrived", army, (target["x"], target["y"]), staging)
        self._arrived = at_wall
        return reachable, staging

    def attack(self, game, state):
        self._tick = state.get("tick", 0)
        units = [u for u in state.get("units", [])
                 if u.get("owner") == self.player and u.get("type") == self.UNIT]
        peace = state.get("peace_ticks_left")
        peaceful = peace > 0 if peace is not None else self._tick < 4800
        self._home_defense = False
        home_lord = None
        if not peaceful:
            home_lord = next((u for u in state.get("units", [])
                              if u.get("owner") == self.player and u.get("type") == "lord"), None)
            self._home_defense = self._guard(game, units, home_lord)
            units = [u for u in units if u["id"] not in self.guard_ids]
        self._army_count = len(units)
        if not units:
            self._decision("peace rush" if peaceful else "no army", None)
            if self._home_defense:
                game.look(home_lord["x"], home_lord["y"])
            return
        filtered = dict(state, units=[u for u in state.get("units", [])
                                     if u.get("owner") != self.player or u.get("type") != self.UNIT
                                     or u["id"] not in self.guard_ids or peaceful])
        old_stall_ticks = self.STALL_TICKS
        self.STALL_TICKS = 0
        self._marching = True
        try:
            return Rush2Bot.attack(self, game, filtered)
        finally:
            self._marching = False
            self.STALL_TICKS = old_stall_ticks
            if self._home_defense:
                game.look(home_lord["x"], home_lord["y"])


class Rush3G0Bot(Rush3Bot):
    GUARD = 0


class Rush3G16Bot(Rush3Bot):
    GUARD = 16


POLICIES["rush3"] = Rush3Bot
POLICIES["rush3_g0"] = Rush3G0Bot
POLICIES["rush3_g16"] = Rush3G16Bot


class CastleAssaultBot(Castle2Bot, AssaultBot):
    """Build castle2's enclosure, then attack with eight swordsmen.

    Eight avoids sending a lone recruit forward while still leaving time to attack.
    Keep the inside post until eight archers have received tower moves, or until
    tick 4500, whichever comes first. Then replace it with an outside post.
    If demolition fails, retain the inside post and still build outside. Smoke3
    showed recruits at the campfire inside the ring despite an outside post;
    post placement does not determine where recruits appear.
    After peace, batches of eight inside swordsmen leave through the gate;
    it is closed when they leave or after 800 ticks. Only outside troops attack.
    Gate-open ticks measure elapsed time from accepted opening to accepted close;
    they are not a measurement of the engine's physical gate animation.
    """
    ATTACK_ARMY = 8

    def __init__(self, player=1):
        super().__init__(player)
        self.attack_started_tick = None
        self.hybrid_error = None
        self.army_max = 0
        self.post_outside = False
        self.inside_post_demolished = False
        self.spawn_inside = 0
        self.spawn_outside = 0
        self._seen_swords = set()
        self._post_transition = False
        self._demolish_pending = False
        self._demolish_failed = False
        self._fallback_build_requested = False
        self._inside_post_id = None
        self.sorties = 0
        self.gate_open_ticks = 0
        self.swords_outside_max = 0
        self.attack_orders_accepted = 0
        self.attack_orders_executed = 0
        self._sortie_ids = set()
        self._sortie_open_tick = None
        self._gate_command = None
        self._closing_sortie = None
        self._sortie_counted_tick = None

    SORTIE_TICKS = 800

    def resolved(self, result):
        for name, item in zip(self.pending, result.get("results", [])):
            if name in ("attack", "attack_wall", "attack_building") and item.get("ok") is True:
                self.attack_orders_executed += 1
            if name == "set_gate" and self._gate_command:
                if item.get("ok") is not True:
                    if self._gate_command == "open":
                        self._sortie_open_tick = None
                        self._sortie_ids.clear()
                        self.sorties -= 1
                    elif self._closing_sortie:
                        self._sortie_open_tick, self._sortie_ids = self._closing_sortie
                self._closing_sortie = None
                self._gate_command = None
        if self._demolish_pending:
            for name, item in zip(self.pending, result.get("results", [])):
                if name == "demolish" and item.get("ok") is not True:
                    self._demolish_failed = True
        self._demolish_pending = False
        super().resolved(result)

    def _outside_post(self, game):
        placement = game._call("mvm_diagnostics", action="placement", building="mercenary_post")
        home, enemy = placement["home"], placement["enemy"]
        near = ((2*home[0]+enemy[0])//3, (2*home[1]+enemy[1])//3)
        left, top, right, bottom = self._plan["bounds"]
        protected = set()
        for a, b in self._plan["lines"]:
            protected.update(self._line(a, b))
        gx, gy = self._plan["gate"]
        protected.update((x, y) for x in range(gx, gx+5) for y in range(gy, gy+5))
        for tx, ty in self._plan["towers"]:
            protected.update((x, y) for x in range(tx, tx+3) for y in range(ty, ty+3))
        for site in game.find_sites("mercenary_post", limit=50, near=near):
            x, y = site["x"], site["y"]
            footprint = [(a, b) for a in range(x, x+4) for b in range(y, y+4)]
            if not (x+3 < left-1 or x > right+1 or y+3 < top-1 or y > bottom+1):
                continue
            if any((a+dx, b+dy) in protected for a, b in footprint
                   for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                continue
            if not all((a-home[0])**2+(b-home[1])**2 <= (a-enemy[0])**2+(b-enemy[1])**2
                       for a, b in footprint):
                continue
            # Select a front-facing site rather than one behind the keep.
            if (x+1.5-home[0])*(enemy[0]-home[0]) + (y+1.5-home[1])*(enemy[1]-home[1]) <= 0:
                continue
            before = len(self.pending)
            self.order(game, "build", "mercenary_post", x, y)
            return len(self.pending) > before
        self.error = "no outside mercenary post site in own half"
        return False

    def _build_near(self, game, building, near):
        if building == "mercenary_post" and self._post_transition:
            if self.inside_post_demolished:
                return self._outside_post(game)
            return False
        return super()._build_near(game, building, near)

    def step(self, game):
        super().step(game)
        try:
            self._hybrid_step(game)
        except CrusaderError as exc:
            if self.hybrid_error is None:
                self.hybrid_error = str(exc)

    def _hybrid_step(self, game):
        state = game.state()
        units = [u for u in state.get("units", []) if u.get("owner") == self.player]
        swords = [u for u in units if u.get("type") == self.UNIT]
        self.army_max = max(self.army_max, len(swords))
        if self._plan:
            left, top, right, bottom = self._plan["bounds"]
            posts = [b for b in state.get("buildings", []) if b.get("type") == "mercenary_post"]
            outside = lambda b: (b["x"]+3 < left or b["x"] > right or
                                 b["y"]+3 < top or b["y"] > bottom)
            self.post_outside = any(outside(b) for b in posts)
            for unit in swords:
                if unit["id"] not in self._seen_swords:
                    self._seen_swords.add(unit["id"])
                    if left < unit["x"] < right and top < unit["y"] < bottom:
                        self.spawn_inside += 1
                    else:
                        self.spawn_outside += 1
            inside = next((b for b in posts if not outside(b)), None)
            if self._inside_post_id is not None and not any(b.get("id") == self._inside_post_id for b in posts):
                self.inside_post_demolished = True
            if (self.ring_done and inside and not self._post_transition and not self._demolish_failed and
                (len(self._moved_ids) >= 8 or state.get("tick", 0) >= 4500)):
                self._inside_post_id = inside["id"]
                before = len(self.pending)
                self.order(game, "demolish", inside["id"])
                if len(self.pending) > before:
                    self._post_transition = True
                    self._demolish_pending = True
                else:
                    self._demolish_failed = True
                    self._post_transition = True
            if self.ring_done and not posts and "build" not in self.pending:
                self._outside_post(game)
            elif self._demolish_failed and not self.post_outside and not self._fallback_build_requested:
                self._fallback_build_requested = self._outside_post(game)
        if self.ring_done and self.post_outside and "recruit" not in self.pending:
            count = min(10, state.get("idle_peasants", 0), state.get("gold", 0)//self.COST)
            if count:
                self.order(game, "recruit", self.UNIT, count)
        peace = state.get("peace_ticks_left")
        peaceful = peace > 0 if peace is not None else state.get("tick", 0) < 4800
        if not self._plan:
            return
        tick = state.get("tick", 0)
        left, top, right, bottom = self._plan["bounds"]
        def is_inside(unit):
            return left <= unit["x"] <= right and top <= unit["y"] <= bottom
        outside_swords = [unit for unit in swords if not is_inside(unit)]
        inside_swords = [unit for unit in swords if is_inside(unit)]
        self.swords_outside_max = max(self.swords_outside_max, len(outside_swords))
        if peaceful:
            return
        gx, gy = self._plan["gate"]
        gate = next((b for b in state.get("buildings", [])
                     if b.get("type") in ("gatehouse", "gatehouse_turned")
                     and (b.get("x"), b.get("y")) == (gx, gy)), None)
        if self._sortie_open_tick is not None:
            self.gate_open_ticks += max(0, tick - self._sortie_counted_tick)
            self._sortie_counted_tick = tick
            elapsed = tick - self._sortie_open_tick
            remaining = self._sortie_ids.intersection(u["id"] for u in inside_swords)
            if gate and (not remaining or elapsed >= self.SORTIE_TICKS):
                before = len(self.pending)
                self.order(game, "set_gate", gate["id"], False)
                if len(self.pending) > before:
                    self._closing_sortie = (self._sortie_open_tick, self._sortie_ids.copy())
                    self._sortie_open_tick = None
                    self._sortie_ids.clear()
                    self._gate_command = "close"
        elif gate and len(inside_swords) >= self.ATTACK_ARMY:
            # Search outward from the gate's exterior, closest tiles first.
            rx, ry = gx + 2, bottom + 4
            rows = game.map().splitlines()
            candidates = ((x, y) for d in range(799)
                          for x in range(max(0, rx-d), min(399, rx+d)+1)
                          for y in sorted({ry-(d-abs(x-rx)), ry+(d-abs(x-rx))})
                          if 0 <= y <= 399 and (x < left or x > right or y < top or y > bottom))
            rally = next(((x, y) for x, y in candidates if rows[y][x] in (".", ",")), None)
            if rally:
                before = len(self.pending)
                self.order(game, "set_gate", gate["id"], True)
                if len(self.pending) > before:
                    self._gate_command = "open"
                    self._sortie_open_tick = tick
                    self._sortie_counted_tick = tick
                    self._sortie_ids = {u["id"] for u in inside_swords}
                    self.sorties += 1
                    self.order(game, "move", [u["id"] for u in inside_swords], *rally)
        if outside_swords:
            before = len(self.pending)
            filtered = dict(state, units=[u for u in state.get("units", [])
                                         if u.get("owner") != self.player or u.get("type") != self.UNIT
                                         or not is_inside(u)])
            AssaultBot.attack(self, game, filtered)
            attacks = sum(name in ("attack", "attack_wall", "attack_building") for name in self.pending[before:])
            self.attack_orders_accepted += attacks
            if self.attack_started_tick is None and attacks:
                self.attack_started_tick = tick


POLICIES["castle_assault"] = CastleAssaultBot


class SoakBot(RushBot):
    """Exercise mixed queued orders without deliberately attacking enemy lords."""
    def step(self, game):
        try:
            state = game.state()
            buildings = state.get("buildings", [])
            keep = next((b for b in buildings if b.get("type") == "keep"), {"x": 100, "y": 100})
            near = (keep["x"] + 8, keep["y"] + 8)
            missing = next((name for name in ("market", "armory", "mercenary_post", "barracks")
                            if not any(b.get("type") == name for b in buildings)), "woodcutter")
            sites = game.find_sites(missing, limit=1, near=near)
            x, y = (sites[0]["x"], sites[0]["y"]) if sites else near
            own = [u for u in state.get("units", []) if u.get("owner") == self.player
                   and u.get("type") != "lord"]
            ids = [u["id"] for u in own[:1]]
            # Invalid IDs still exercise targeting checks when there are no troops.
            ids = ids or [999999]
            orders = [
                ("build", (missing, x, y)), ("build", (missing, x, y)),
                ("build_wall", (x + 1, y, x + 4, y)),
                ("build_wall", (x, y + 1, x + 3, y + 1, "stairs")),
                # Knights need both weapons before their horse check is reached.
                ("trade", ("swords", 5)),
                ("trade", ("metal_armor", 5)),
                ("trade", ("wood", -5)),
                ("trade", ("stone", 500)),
                ("recruit", ("slave", 50)),
                ("recruit", ("knight", 1)),
                ("move", (ids, keep["x"], keep["y"])),
                ("attack", (ids, 999999)),
            ]
            for name, args in orders:
                self.order(game, name, *args)
        finally:
            self.turn += 1


POLICIES["soak"] = SoakBot
{"ts": "2026-11-13T05:06:59.273049+00:00", "agent": "soak", "event": "verified", "detail": "dry-run and mvm_bot_check executed: MVM-SOAK DRY-RUN PASS\nplayer 1 attack execution refused: test\nplayer 1 build submission refused: refused\nBOT-OFFLINE PASS\n"}
