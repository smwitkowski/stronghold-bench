"""SDK-only rush and economy-then-rush players for referee matches."""
from crusader import CrusaderError


class RushBot:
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
                count = min(10, state.get("idle_peasants", 0), state.get("gold", 0) // 80)
                if count:
                    self.order(game, "recruit", "arabian_swordsman", count)
            self.attack(game, state)
        finally:
            self.turn += 1

    def attack(self, game, state):
        units = [u["id"] for u in state.get("units", [])
                 if u.get("owner") == self.player and u.get("type") == "arabian_swordsman"]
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


POLICIES = {"nop": NopBot, "turtle": TurtleBot, "economy": EconomyBot, "rush": RushBot}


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
