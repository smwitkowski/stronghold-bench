"""Stand-in Crusader engine used until the UCP3 backend exists (M0).

The bridge only relies on: Game(scenario, seed), .state(), .ascii_map(), the
command methods (which raise GameError with a reason), and .events, a list the
bridge drains into its signed log. A UCP3 backend has to provide the same.
"""
import math
import random

TICKS_PER_MONTH = 300
MAX_ADVANCE = 3000

# map tiles: '.' sand, ',' grass (farms need it), '~' water, '^' rock,
# 'K' keep, '#' wall, 'T' tower, 'D' gate
PASSABLE = set(".,")
BUILDABLE = set(".,")

BUILDINGS = {
    "hovel":         {"char": "h", "cost": {"wood": 6},  "size": 3, "workers": 0, "housing": 8},
    "woodcutter":    {"char": "w", "cost": {"wood": 3},  "size": 2, "workers": 1, "out": ("wood", 12)},
    "market":        {"char": "m", "cost": {"wood": 5},  "size": 4, "workers": 0},
    "chapel":        {"char": "c", "cost": {"gold": 250}, "size": 3, "workers": 0, "popularity": 2},
    "apple_orchard": {"char": "a", "cost": {"wood": 5},  "size": 5, "workers": 1, "grass": True, "out": ("apples", 12)},
    "dairy_farm":    {"char": "d", "cost": {"wood": 10}, "size": 4, "workers": 1, "grass": True, "out": ("cheese", 10)},
    "hunters_post":  {"char": "p", "cost": {"wood": 5},  "size": 2, "workers": 1, "out": ("meat", 10)},
    "wheat_farm":    {"char": "f", "cost": {"wood": 15}, "size": 4, "workers": 1, "grass": True, "out": ("wheat", 16)},
    "mill":          {"char": "n", "cost": {"wood": 20}, "size": 2, "workers": 3, "convert": ("wheat", "flour", 48, 1)},
    "bakery":        {"char": "k", "cost": {"wood": 10}, "size": 2, "workers": 1, "convert": ("flour", "bread", 16, 2)},
}
MEAT_CAP = 30  # wildlife on the map limits total meat per month
FOODS = ("apples", "cheese", "meat", "bread")
GOODS = FOODS + ("wood", "stone", "wheat", "flour")
PRICES = {  # (buy, sell) per unit, needs a market
    "wood": (4, 1), "stone": (14, 7), "wheat": (23, 11), "flour": (32, 16),
    "apples": (8, 4), "cheese": (8, 4), "meat": (8, 4), "bread": (8, 4),
}

RATIONS = {"none": (0, -8), "half": (0.5, -4), "normal": (1, 0), "extra": (1.5, 4), "double": (2, 8)}
# tax level -> (gold per peasant per month, popularity per month); negative = bribe
TAX = {-3: (-1.0, 7), -2: (-0.8, 5), -1: (-0.6, 3), 0: (0, 1), 1: (0.6, -2), 2: (0.8, -4),
       3: (1.0, -6), 4: (1.2, -8), 5: (1.4, -12), 6: (1.6, -16), 7: (1.8, -20), 8: (2.0, -24)}
KEEP_HOUSING = 12

UNITS = {  # hp, damage per tick, range (tiles), speed (tiles per tick), gold
    "archer":      {"hp": 30,  "dps": 1.0, "range": 8, "speed": 0.20, "cost": 20},
    "crossbowman": {"hp": 50,  "dps": 1.8, "range": 7, "speed": 0.15, "cost": 40},
    "spearman":    {"hp": 40,  "dps": 1.2, "range": 1, "speed": 0.20, "cost": 8},
    "maceman":     {"hp": 90,  "dps": 2.5, "range": 1, "speed": 0.22, "cost": 30},
    "swordsman":   {"hp": 200, "dps": 3.5, "range": 1, "speed": 0.10, "cost": 60},
    "lord":        {"hp": 600, "dps": 5.0, "range": 1, "speed": 0.15, "cost": None},
}
TOWER_RANGE_BONUS = 3
TOWER_CAPACITY = 4  # units per tower tile
TOWER_COVER = 0.25  # arrow damage taken on a tower
HIT_CHANCE = 0.75
GATE_HP = 3000


class GameError(Exception):
    pass


class Game:
    def __init__(self, scenario, seed=0):
        self.rng = random.Random(seed)
        self.tiles = [list(r) for r in scenario["map"]]
        self.h, self.w = len(self.tiles), len(self.tiles[0])
        self.tick = 0
        self.budget = scenario["tick_budget"]
        self.economy = scenario.get("economy", True)
        self.gold = float(scenario["gold"])
        self.stock = {g: float(scenario.get("stock", {}).get(g, 0)) for g in GOODS}
        self.popularity = float(scenario.get("popularity", 60))
        self.population = scenario.get("population", 8)
        self.tax = scenario.get("tax", 0)
        self.rations = scenario.get("rations", "normal")
        self.gate_hp = GATE_HP
        self.siege = scenario.get("siege")  # {"tick", "x", "y", "units": {type: n}}
        self.siege_spawned = self.siege_over = False
        self.events, self._month = [], self._new_month()
        self.game_over = None
        self.buildings, self.units, self._next_id = {}, {}, 1
        kx, ky = next((x, y) for y, r in enumerate(self.tiles) for x, c in enumerate(r) if c == "K")
        self.keep = (kx + 1.5, ky + 1.5)
        self.lord = self._spawn("lord", "blue", *self.keep)
        for b in scenario.get("buildings", []):
            self._place(b["type"], b["x"], b["y"])

    # ---- helpers
    def _id(self):
        self._next_id += 1
        return self._next_id - 1

    def _spawn(self, kind, owner, x, y):
        u = {"id": self._id(), "type": kind, "owner": owner, "x": float(x), "y": float(y),
             "hp": float(UNITS[kind]["hp"]), "dest": None, "target": None}
        self.units[u["id"]] = u
        return u

    def _emit(self, kind, **data):
        self.events.append({"type": kind, "tick": self.tick, **data})

    def _new_month(self):
        return {"produced": {f: 0.0 for f in FOODS}, "tax_income": 0.0}

    def _tile(self, x, y):
        x, y = int(round(x)), int(round(y))
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.tiles[y][x]
        return None

    def _occupied(self):
        occ = {}
        for b in self.buildings.values():
            s = BUILDINGS[b["type"]]["size"]
            for dy in range(s):
                for dx in range(s):
                    occ[(b["x"] + dx, b["y"] + dy)] = b["id"]
        return occ

    def _site_error(self, kind, x, y, occ):
        spec = BUILDINGS[kind]
        s = spec["size"]
        if x < 0 or y < 0 or x + s > self.w or y + s > self.h:
            return "out of bounds"
        for dy in range(s):
            for dx in range(s):
                t = self.tiles[y + dy][x + dx]
                if (x + dx, y + dy) in occ:
                    return f"overlaps building {occ[(x + dx, y + dy)]}"
                if t not in BUILDABLE:
                    return f"tile ({x + dx},{y + dy}) is {t!r}, not buildable"
                if spec.get("grass") and t != ",":
                    return f"tile ({x + dx},{y + dy}) is not grass"
        return None

    def _place(self, kind, x, y):
        b = {"id": self._id(), "type": kind, "x": x, "y": y}
        self.buildings[b["id"]] = b
        return b

    def _check(self, cond, msg):
        if self.game_over:
            raise GameError(f"game over: {self.game_over}")
        if not cond:
            raise GameError(msg)

    def housing(self):
        return KEEP_HOUSING + sum(BUILDINGS[b["type"]].get("housing", 0) for b in self.buildings.values())

    def _staffed(self):
        """Workers go to buildings in build order; returns ids of fully staffed ones."""
        free, staffed = self.population, set()
        for bid in sorted(self.buildings):
            need = BUILDINGS[self.buildings[bid]["type"]]["workers"]
            if need <= free:
                free -= need
                staffed.add(bid)
        return staffed, free

    # ---- commands
    def build(self, building, x, y):
        self._check(building in BUILDINGS, f"unknown building {building!r}; one of {sorted(BUILDINGS)}")
        err = self._site_error(building, x, y, self._occupied())
        self._check(err is None, f"cannot place {building} at ({x},{y}): {err}")
        cost = BUILDINGS[building]["cost"]
        for res, n in cost.items():
            have = self.gold if res == "gold" else self.stock[res]
            self._check(have >= n, f"{building} needs {n} {res}, have {int(have)}")
        for res, n in cost.items():
            if res == "gold":
                self.gold -= n
            else:
                self.stock[res] -= n
        return self._place(building, x, y)

    def demolish(self, building_id):
        self._check(building_id in self.buildings, f"no building {building_id}")
        del self.buildings[building_id]
        return {"ok": True}

    def set_tax(self, level):
        self._check(level in TAX, f"tax level must be in {min(TAX)}..{max(TAX)}")
        self.tax = level
        return {"tax": level}

    def set_rations(self, level):
        self._check(level in RATIONS, f"rations must be one of {list(RATIONS)}")
        self.rations = level
        return {"rations": level}

    def trade(self, good, qty):
        self._check(good in PRICES, f"cannot trade {good!r}; one of {sorted(PRICES)}")
        self._check(any(b["type"] == "market" for b in self.buildings.values()), "trading needs a market")
        self._check(isinstance(qty, int) and qty != 0, "qty must be a non-zero integer (negative sells)")
        buy, sell = PRICES[good]
        if qty > 0:
            self._check(self.gold >= qty * buy, f"buying {qty} {good} costs {qty * buy} gold, have {int(self.gold)}")
            self.gold -= qty * buy
        else:
            self._check(self.stock[good] >= -qty, f"have only {int(self.stock[good])} {good}")
            self.gold += -qty * sell
        self.stock[good] += qty
        return {"gold": int(self.gold), good: int(self.stock[good])}

    def recruit(self, unit, count):
        self._check(unit in UNITS and UNITS[unit]["cost"], f"cannot recruit {unit!r}")
        self._check(isinstance(count, int) and 1 <= count <= 100, "count must be 1..100")
        cost = UNITS[unit]["cost"] * count
        self._check(self.gold >= cost, f"{count} {unit} cost {cost} gold, have {int(self.gold)}")
        self.gold -= cost
        kx, ky = self.keep
        return [self._spawn(unit, "blue", kx + self.rng.uniform(-2, 2), ky + 2.5)["id"] for _ in range(count)]

    def _mine(self, ids):
        ids = list(ids)
        self._check(ids, "no unit ids given")
        for i in ids:
            u = self.units.get(i)
            self._check(u is not None, f"no unit {i}")
            self._check(u["owner"] == "blue", f"unit {i} is not yours")
        return [self.units[i] for i in ids]

    def move(self, unit_ids, x, y):
        units = self._mine(unit_ids)
        t = self._tile(x, y)
        self._check(t is not None and t not in "~^", f"({x},{y}) is not walkable")
        if t == "T":
            on = sum(1 for u in self.units.values() if u["owner"] == "blue" and u["id"] not in unit_ids
                     and (u["dest"] or (u["x"], u["y"])) == (x, y))
            self._check(on + len(units) <= TOWER_CAPACITY, f"tower tile ({x},{y}) holds {TOWER_CAPACITY} units, {on} already assigned")
        for u in units:
            u["dest"], u["target"] = (x, y), None
        return {"ok": True}

    def attack(self, unit_ids, target_id):
        units = self._mine(unit_ids)
        tgt = self.units.get(target_id)
        self._check(tgt is not None and tgt["owner"] != "blue", f"no enemy unit {target_id}")
        for u in units:
            u["target"], u["dest"] = target_id, None
        return {"ok": True}

    def find_sites(self, building, limit=5, near=None):
        self._check(building in BUILDINGS, f"unknown building {building!r}")
        occ, s = self._occupied(), BUILDINGS[building]["size"]
        cx, cy = near or self.keep
        spots = [(x, y) for y in range(self.h - s + 1) for x in range(self.w - s + 1)
                 if self._site_error(building, x, y, occ) is None]
        spots.sort(key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
        return [{"x": x, "y": y} for x, y in spots[:limit]]

    def advance(self, ticks):
        self._check(isinstance(ticks, int) and 1 <= ticks <= MAX_ADVANCE, f"ticks must be 1..{MAX_ADVANCE}")
        self._check(self.tick < self.budget, "tick budget exhausted")
        for _ in range(min(ticks, self.budget - self.tick)):
            self._step()
            if self.game_over:
                break
        return {"tick": self.tick, "ticks_left": self.budget - self.tick, "game_over": self.game_over}

    # ---- simulation
    def _step(self):
        self.tick += 1
        if self.economy:
            self._produce()
        if self.siege and not self.siege_spawned and self.tick >= self.siege["tick"]:
            self.siege_spawned = True
            for kind, n in self.siege["units"].items():
                for _ in range(n):
                    self._spawn(kind, "red", self.siege["x"] + self.rng.uniform(-3, 3),
                                self.siege["y"] + self.rng.uniform(-3, 3))
            self._emit("siege_arrived", units=self.siege["units"])
        self._combat()
        if self.tick % TICKS_PER_MONTH == 0:
            self._month_end()

    def _produce(self):
        staffed, _ = self._staffed()
        meat_rate = 0.0
        for bid in sorted(staffed):
            spec = BUILDINGS[self.buildings[bid]["type"]]
            if "out" in spec:
                good, rate = spec["out"]
                if good == "meat":
                    meat_rate += rate
                    continue
                self._add(good, rate / TICKS_PER_MONTH)
            elif "convert" in spec:
                src, dst, rate, mult = spec["convert"]
                n = min(self.stock[src], rate / TICKS_PER_MONTH)
                self.stock[src] -= n
                self._add(dst, n * mult)
        self._add("meat", min(meat_rate, MEAT_CAP) / TICKS_PER_MONTH)

    def _add(self, good, n):
        self.stock[good] += n
        if good in FOODS:
            self._month["produced"][good] += n

    def _month_end(self):
        m = self._month
        if self.economy:
            mult, food_pop = RATIONS[self.rations]
            need = self.population * mult
            have = {f: self.stock[f] for f in FOODS if self.stock[f] > 0.5}
            total = sum(have.values())
            if need and total >= need:
                for f, n in have.items():
                    self.stock[f] -= need * n / total
                food_pop += len(have) - 1
            elif need:
                for f in FOODS:
                    self.stock[f] = 0.0
                food_pop = RATIONS["none"][1]
                self._emit("starvation", needed=round(need), had=round(total))
            rate, tax_pop = TAX[self.tax]
            income = rate * self.population
            if self.gold + income < 0:  # can't afford the bribe
                self.tax, rate, tax_pop, income = 0, *TAX[0], 0.0
                self._emit("tax_reset", reason="not enough gold for bribes")
            self.gold += income
            m["tax_income"] = income
            chapels = sum(BUILDINGS[b["type"]].get("popularity", 0) for b in self.buildings.values())
            delta = food_pop + tax_pop + chapels
            self.popularity = max(0.0, min(100.0, self.popularity + delta))
            room = self.housing() - self.population
            if self.popularity >= 50:
                self.population += max(0, min(room, 4 + int(self.popularity - 50) // 4))
            else:
                self.population -= min(self.population, int(50 - self.popularity) // 4 + 1)
            if self.population == 0:
                self.game_over = "town abandoned"
                self._emit("game_over", reason=self.game_over)
        mult = RATIONS[self.rations][0]
        self._emit("month_end", month=self.tick // TICKS_PER_MONTH,
                   food_produced=round(sum(m["produced"].values()), 2),
                   produced={k: round(v, 2) for k, v in m["produced"].items()},
                   tax_income=round(m["tax_income"], 2), gold=round(self.gold, 2),
                   popularity=round(self.popularity, 2), population=self.population,
                   food_stock=round(sum(self.stock[f] for f in FOODS), 2),
                   food_need=self.population * mult, rations=self.rations, tax=self.tax,
                   lord_hp=round(self.lord["hp"], 1))
        self._month = self._new_month()

    def _blocked(self, u, x, y):
        t = self._tile(x, y)
        if t is None or t in "~^":
            return True
        if u["owner"] == "red":
            return t in "#T" or (t == "D" and self.gate_hp > 0)
        return False

    def _walk(self, u, tx, ty):
        dx, dy = tx - u["x"], ty - u["y"]
        d = math.hypot(dx, dy)
        if d < 0.05:
            return
        step = min(UNITS[u["type"]]["speed"], d)
        for nx, ny in ((u["x"] + dx / d * step, u["y"] + dy / d * step),
                       (u["x"] + math.copysign(step, dx), u["y"]) if abs(dx) > 0.05 else None,
                       (u["x"], u["y"] + math.copysign(step, dy)) if abs(dy) > 0.05 else None):
            if nx is not None and not self._blocked(u, nx, ny):
                u["x"], u["y"] = nx, ny
                return

    def _range(self, u):
        r = UNITS[u["type"]]["range"]
        if r > 1 and self._tile(u["x"], u["y"]) == "T":
            r += TOWER_RANGE_BONUS
        return r + 0.5

    def _hit(self, a, b):
        if self.rng.random() > HIT_CHANCE:
            return
        dmg = UNITS[a["type"]]["dps"]
        if UNITS[a["type"]]["range"] > 1 and self._tile(b["x"], b["y"]) == "T":
            dmg *= TOWER_COVER
        b["hp"] -= dmg

    def _combat(self):
        alive = [u for u in self.units.values() if u["hp"] > 0]
        red = [u for u in alive if u["owner"] == "red"]
        blue = [u for u in alive if u["owner"] == "blue"]
        gate = next(((x + 0.0, y + 0.0) for y, r in enumerate(self.tiles) for x, c in enumerate(r) if c == "D"), None)
        for u in alive:
            foes = blue if u["owner"] == "red" else red
            dist = lambda f: math.hypot(f["x"] - u["x"], f["y"] - u["y"])
            rng = self._range(u)
            if u["target"] in self.units and self.units[u["target"]]["hp"] > 0:
                tgt = self.units[u["target"]]
                if dist(tgt) <= rng:
                    self._hit(u, tgt)
                else:
                    self._walk(u, tgt["x"], tgt["y"])
                continue
            if UNITS[u["type"]]["range"] == 1:  # melee can't reach units up on walls and towers
                foes = [f for f in foes if self._tile(f["x"], f["y"]) not in "#T"]
            near = min(foes, key=dist, default=None)
            if near and dist(near) <= rng:
                self._hit(u, near)
                continue
            if u["owner"] == "blue":
                if u["dest"]:
                    self._walk(u, *u["dest"])
                elif near and UNITS[u["type"]]["range"] == 1 and dist(near) <= 4:
                    self._walk(u, near["x"], near["y"])
                continue
            # attackers: break the gate, then go for the lord
            if gate and self.gate_hp > 0:
                if math.hypot(gate[0] - u["x"], gate[1] - u["y"]) <= 1.5:
                    if self.rng.random() <= HIT_CHANCE:  # arrows barely scratch a gate
                        self.gate_hp -= UNITS[u["type"]]["dps"] * (1 if UNITS[u["type"]]["range"] == 1 else 0.25)
                        if self.gate_hp <= 0:
                            self._emit("gate_destroyed")
                else:
                    self._walk(u, *gate)
            else:
                self._walk(u, self.lord["x"], self.lord["y"])
        for u in alive:
            if u["hp"] <= 0:
                del self.units[u["id"]]
                if u is self.lord:
                    self.game_over = "lord killed"
                    self._emit("lord_died")
                    self._emit("game_over", reason=self.game_over)
        if self.siege_spawned and not self.siege_over and not self.game_over \
                and not any(u["owner"] == "red" for u in self.units.values()):
            self.siege_over = True
            self._emit("siege_defeated", gold=round(self.gold, 2),
                       blue_units=sum(1 for u in self.units.values() if u["owner"] == "blue"))

    # ---- observation
    def state(self):
        staffed, idle = self._staffed()
        return {
            "tick": self.tick, "month": self.tick // TICKS_PER_MONTH, "ticks_per_month": TICKS_PER_MONTH,
            "ticks_left": self.budget - self.tick, "game_over": self.game_over,
            "gold": int(self.gold), "popularity": round(self.popularity, 1),
            "population": self.population, "housing": self.housing(), "idle_peasants": idle,
            "tax": self.tax, "rations": self.rations,
            "stock": {g: int(v) for g, v in self.stock.items()},
            "gate_hp": round(self.gate_hp, 1) if any("D" in r for r in self.tiles) else None,
            "buildings": [{**b, "staffed": b["id"] in staffed} for b in self.buildings.values()],
            "units": [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in u.items()}
                      for u in self.units.values()],
        }

    def ascii_map(self):
        grid = [r[:] for r in self.tiles]
        for b in self.buildings.values():
            s = BUILDINGS[b["type"]]["size"]
            ch = BUILDINGS[b["type"]]["char"]
            for dy in range(s):
                for dx in range(s):
                    grid[b["y"] + dy][b["x"] + dx] = ch
        for u in self.units.values():
            x, y = int(round(u["x"])), int(round(u["y"]))
            if 0 <= x < self.w and 0 <= y < self.h:
                grid[y][x] = "@" if u["type"] == "lord" else ("+" if u["owner"] == "blue" else "x")
        return "\n".join("".join(r) for r in grid)
