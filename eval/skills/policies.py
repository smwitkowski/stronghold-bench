"""Scripted Skills policies: the existing league bots plus small purpose-built ones. Each is a seat policy with
step(game) before the turn ends and resolved(result) after it, like env.opponents.RushBot. They read only what the
seat's own state() shows and use ordinary SDK orders; none is tuned to a challenge's scoring internals."""
from crusader import CrusaderError

from env.opponents import POLICIES as LEAGUE, RushBot

FOODS = ("apples", "cheese", "meat", "bread")


class SkillBot(RushBot):
    """RushBot's order bookkeeping plus helpers. A turn stops placing orders when the slice's order cap is spent."""
    def order(self, game, name, *args, **kwargs):
        if self._left <= 0:
            return None
        try:
            value = getattr(game, name)(*args, **kwargs)
        except CrusaderError:
            self.refused += 1
            return None
        self._left -= 1
        self.accepted += 1
        self.pending.append(name)
        return value

    def place(self, game, kind, near):
        try:
            sites = game.find_sites(kind, limit=1, near=near) if near else game.find_sites(kind, limit=1)
        except CrusaderError:
            return None
        return self.order(game, "build", kind, sites[0]["x"], sites[0]["y"]) if sites else None

    def step(self, game):
        try:
            state = game.state()
            self._left = int(state.get("orders_remaining", state.get("order_cap", 12)))
            own = state.get("buildings", [])
            self.counts = {}
            for b in own:
                self.counts[b.get("type")] = self.counts.get(b.get("type"), 0) + 1
            keep = next((b for b in own if b.get("type") == "keep"), None)
            self.home = (keep["x"] + 3, keep["y"] + 3) if keep else None
            self.play(game, state)
        finally:
            self.turn += 1

    def play(self, game, state):
        raise NotImplementedError

    def need(self, game, kind, count, near=None):
        """Place one more `kind` if fewer than count exist (one per turn: the count comes from this turn's state)."""
        if self.counts.get(kind, 0) < count:
            self.place(game, kind, near or self.home)

    def food(self, state):
        stock = state.get("stock") or {}
        return sum(stock.get(f, 0) for f in FOODS)

    def own_units(self, state, kind=None):
        units = [u for u in state.get("units", []) if u.get("owner") == self.player]
        if not units:  # over 100 units the view lists groups
            units = [{"id": i, "type": g.get("type"), "x": g.get("x"), "y": g.get("y")}
                     for g in state.get("unit_groups", []) for i in g.get("unit_ids", [])]
        return [u for u in units if kind is None or u.get("type") == kind]


class FarmerBot(SkillBot):
    """Food first: a granary, four apple orchards, two woodcutters, hovels as housing fills; normal rations once food is
    stored. Tax stays where the save left it."""
    ORCHARDS, WOODCUTTERS, HOVELS = 4, 2, 4

    def play(self, game, state):
        if state.get("rations") == "none" and self.food(state) >= 10:
            self.order(game, "set_rations", "normal")
        self.need(game, "granary", 1)
        self.need(game, "apple_orchard", self.ORCHARDS)
        self.need(game, "woodcutter", self.WOODCUTTERS)
        if state.get("housing", 0) - state.get("population", 0) <= 2:
            self.need(game, "hovel", self.HOVELS)


class TaxmanBot(FarmerBot):
    """FarmerBot plus a popularity-led tax: up one level (to +4) at popularity 70 or more, down one under 55."""
    def play(self, game, state):
        super().play(game, state)
        pop, tax = state.get("popularity"), state.get("tax")
        if isinstance(pop, (int, float)) and isinstance(tax, int):
            want = min(4, tax + 1) if pop >= 70 else max(0, tax - 1) if pop < 55 else tax
            if want != tax:
                self.order(game, "set_tax", want)


class GougerBot(SkillBot):
    """Negative economy policy: the highest tax (+8) and no rations, set once."""
    def play(self, game, state):
        if state.get("tax") != 8:
            self.order(game, "set_tax", 8)
        if state.get("rations") != "none":
            self.order(game, "set_rations", "none")


class SpenderBot(SkillBot):
    """Negative treasury policy: a mercenary post, then Arabian swordsmen (80 gold) while gold and idle peasants last.
    The soldiers are never ordered anywhere."""
    def play(self, game, state):
        if not self.counts.get("mercenary_post"):
            self.place(game, "mercenary_post", self.home)
            return
        n = min(10, state.get("idle_peasants", 0), state.get("gold", 0) // 80)
        if n > 0:
            self.order(game, "recruit", "arabian_swordsman", n)


class QuarrierBot(FarmerBot):
    """Stock builder: FarmerBot's town plus four woodcutters, a quarry with two ox tethers and a stockpile."""
    WOODCUTTERS = 4

    def play(self, game, state):
        super().play(game, state)
        self.need(game, "stockpile", 1)
        self.need(game, "quarry", 1)
        if self.counts.get("quarry"):
            self.need(game, "ox_tether", 2)


class GuardBot(SkillBot):
    """Home defence: a mercenary post, Arabian archers then swordsmen up to 12 each (75 and 80 gold), kept near the keep;
    every soldier attacks the nearest enemy unit within 25 tiles of the keep. Never leaves home."""
    ARCHERS, SWORDS = 12, 12

    def play(self, game, state):
        if not self.home:
            return
        if not self.counts.get("mercenary_post"):
            self.place(game, "mercenary_post", self.home)
        else:
            gold, idle = state.get("gold", 0), state.get("idle_peasants", 0)
            for kind, cap, cost in (("arabian_archer", self.ARCHERS, 75), ("arabian_swordsman", self.SWORDS, 80)):
                n = min(10, idle, gold // cost, cap - len(self.own_units(state, kind)))
                if n > 0 and self.order(game, "recruit", kind, n) is not None:
                    gold, idle = gold - n * cost, idle - n
        army = [u for u in self.own_units(state) if u.get("type") in ("arabian_archer", "arabian_swordsman")]
        if not army:
            return
        hx, hy = self.home
        enemies = [u for u in state.get("units", []) + ((state.get("enemy") or {}).get("units") or [])
                   if u.get("owner") not in (None, 0, self.player) and isinstance(u.get("x"), int)
                   and (u["x"] - hx) ** 2 + (u["y"] - hy) ** 2 <= 625]
        if enemies:
            target = min(enemies, key=lambda u: (u["x"] - hx) ** 2 + (u["y"] - hy) ** 2)
            self.order(game, "attack", [u["id"] for u in army], target["id"])
        elif self.turn % 5 == 0:
            far = [u["id"] for u in army if isinstance(u.get("x"), int) and (u["x"] - hx) ** 2 + (u["y"] - hy) ** 2 > 64]
            if far:
                self.order(game, "move", far, hx + 4, hy + 4)


class GarrisonBot(GuardBot):
    """GuardBot with the treasury spent on it (18 archers and 20 swordsmen, about 2950 gold) and every soldier set to the
    aggressive stance once, so the garrison also engages on its own when no order comes (after a handoff)."""
    ARCHERS, SWORDS = 18, 20

    def __init__(self, player=1):
        super().__init__(player)
        self.stanced = set()

    def play(self, game, state):
        fresh = [u["id"] for u in self.own_units(state) if u.get("type") in ("arabian_archer", "arabian_swordsman")
                 and u["id"] not in self.stanced]
        if fresh and self.order(game, "set_stance", fresh, "aggressive") is not None:
            self.stanced.update(fresh)
        super().play(game, state)


class EngineerBot(SkillBot):
    """Siege train: an engineers' guild, six engineers (30 gold), then catapults ordered in its own half (by the keep)."""
    def play(self, game, state):
        if not self.home:
            return
        if not self.counts.get("engineers_guild"):
            self.place(game, "engineers_guild", self.home)
            return
        engineers = [u["id"] for u in self.own_units(state, "engineer")]
        if len(engineers) < 6 and state.get("gold", 0) >= 30 and state.get("idle_peasants", 0) > 0:
            self.order(game, "recruit", "engineer", min(6 - len(engineers), state["idle_peasants"], state["gold"] // 30))
        if len(engineers) >= 3 and state.get("gold", 0) >= 150:
            hx, hy = self.home
            try:
                sites = game.find_sites("catapult", limit=1, near=(hx + 8, hy + 8))
            except CrusaderError:
                sites = []
            if sites:
                self.order(game, "build_siege", engineers[:3], "catapult", sites[0]["x"], sites[0]["y"])


class SteadyTaxBot(FarmerBot):
    """FarmerBot with one fixed tax level (+2), set once: a tax meant to hold without further attention."""
    LEVEL = 2

    def play(self, game, state):
        super().play(game, state)
        if state.get("tax") != self.LEVEL:
            self.order(game, "set_tax", self.LEVEL)


class StewardBot(FarmerBot):
    """FarmerBot's food town, then a mercenary post and a small garrison (6 Arabian archers, 6 swordsmen) by the keep."""
    def play(self, game, state):
        super().play(game, state)
        if not self.counts.get("granary") or self.counts.get("apple_orchard", 0) < self.ORCHARDS:
            return
        if not self.counts.get("mercenary_post"):
            self.place(game, "mercenary_post", self.home)
            return
        gold, idle = state.get("gold", 0), state.get("idle_peasants", 0)
        for kind, cost in (("arabian_archer", 75), ("arabian_swordsman", 80)):
            n = min(idle, gold // cost, 6 - len(self.own_units(state, kind)))
            if n > 0 and self.order(game, "recruit", kind, n) is not None:
                gold, idle = gold - n * cost, idle - n


class WallerBot(SkillBot):
    """Encloses the keep with one closed ring of stone wall (half a stone a tile). On its first turn it reads the map and
    takes the smallest ring: the tiles round a square of radius R (6 to 11, round the keep's middle), where the square
    swallows every blocked tile (building, trees, rock, water) its ring touches until the ring is all open ground. Each
    turn it reads the map again and lays the ring tiles that are not wall yet as partial lines. Tiles a unit stands on
    are skipped, so its own units on or beside an unfinished ring tile are sent to the inside tile farthest from the
    ring (soldiers that stand still would otherwise hold a gap open), and the tiles are tried again the next turn."""
    RADII, LIMIT = range(6, 12), 14

    def __init__(self, player=1):
        super().__init__(player)
        self.ring, self.inside = None, None

    @staticmethod
    def contour(blocked, cx, cy, r, limit):
        """(ring, region): the 8-neighbour border of the grown square (it stops a 4-connected flood) and the square;
        None past `limit`."""
        region = {(x, y) for x in range(cx - r + 1, cx + r) for y in range(cy - r + 1, cy + r)}
        while True:
            ring = {(x + dx, y + dy) for x, y in region for dx in (-1, 0, 1) for dy in (-1, 0, 1)} - region
            bad = {p for p in ring if blocked(*p)}
            if not bad:
                return ring, region
            if any(max(abs(x - cx), abs(y - cy)) >= limit for x, y in bad):
                return None
            region |= bad

    @staticmethod
    def runs(tiles):
        """Straight lines covering `tiles`: horizontal runs of two or more first, then the rest as vertical runs."""
        lines, rest = [], set(tiles)
        for axis in (0, 1):
            for p in sorted(rest, key=lambda p: (p[1 - axis], p[axis])):
                if p not in rest:
                    continue
                step = (1, 0) if axis == 0 else (0, 1)
                end = p
                while (end[0] + step[0], end[1] + step[1]) in rest:
                    end = (end[0] + step[0], end[1] + step[1])
                if axis == 0 and end == p:
                    continue
                line = [(p[0] + k * step[0], p[1] + k * step[1]) for k in range(max(end[0] - p[0], end[1] - p[1]) + 1)]
                rest -= set(line)
                lines.append((*p, *end))
        return lines

    def play(self, game, state):
        if not self.home:
            return
        cx, cy, w = *self.home, self.LIMIT + 2
        rows = game.map(cx - w, cy - w, cx + w, cy + w).splitlines()
        def char(x, y):
            row, col = y - cy + w, x - cx + w
            return rows[row][col] if 0 <= row < len(rows) and 0 <= col < len(rows[row]) else " "
        if self.ring is None:
            rings = [self.contour(lambda x, y: char(x, y) not in ".,#", cx, cy, r, self.LIMIT) for r in self.RADII]
            self.ring, region = min((r for r in rings if r), key=lambda r: len(r[0]), default=(set(), set()))
            far = lambda p: min((max(abs(p[0] - q[0]), abs(p[1] - q[1])) for q in self.ring), default=0)
            self.inside = max(sorted(p for p in region if char(*p) in ".,"), key=far, default=None)
        todo = {p for p in self.ring if char(*p) != "#"}
        near = {(x + dx, y + dy) for x, y in todo for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        blockers = [u["id"] for u in self.own_units(state) if (u.get("x"), u.get("y")) in near]
        if blockers and self.inside:
            self.order(game, "move", blockers, *self.inside)
        for line in self.runs(todo):
            self.order(game, "build_wall", *line, "wall", True)


POLICIES = {**LEAGUE, "farmer": FarmerBot, "taxman": TaxmanBot, "gouger": GougerBot, "spender": SpenderBot,
            "quarrier": QuarrierBot, "guard": GuardBot, "garrison": GarrisonBot, "engineer": EngineerBot,
            "steady": SteadyTaxBot, "steward": StewardBot, "waller": WallerBot}
