"""Modular 4-loop SDK bot modeled on Stronghold Crusader's built-in AI architecture."""
from __future__ import annotations

from crusader import CrusaderError

from .config import BotConfig


def _dist2(ax: int, ay: int, bx: int, by: int) -> int:
    return (ax - bx) ** 2 + (ay - by) ** 2


class StrongholdBot:
    """Four-loop parameterized SDK agent:
    1. Popularity, tax & rations controller (mirrors 0x004CAEA0)
    2. Economy & relative castle blueprint builder (mirrors AIV + 0x004F15C0)
    3. Role-tagged unit pools (garrison, home_guard, raiders, assault_wave, engineers)
    4. Thresholded defense, raid & siege dispatch with prioritized order budgeting
    """

    def __init__(self, config: BotConfig, player: int = 1):
        self.config = config
        self.player = player
        self.turn = 0
        self.accepted = 0
        self.refused = 0
        self.pending: list[str] = []
        self.effective: dict[str, int] = {}
        self.execution_refused: dict[str, int] = {}

        # Persistent role-tagged unit pools
        self.pools: dict[str, set[int]] = {
            "garrison": set(),
            "home_guard": set(),
            "raiders": set(),
            "assault_wave": set(),
            "engineers": set(),
        }
        self._ring_attempted = False
        self._last_event_seq = 0
        self._stalled_targets: set[int] = set()
        self._orders_left = 12
        self._contest_hooks: dict = {}  # pending index -> callback, for placements the turn may still refuse

    def on_contested(self, callback) -> None:
        """Run callback() if the order just queued comes back refused as contested when the turn resolves. A placement
        reply of "queued" is provisional in matches: the other seat can win the same tiles that slice."""
        self._contest_hooks[len(self.pending) - 1] = callback

    def order(self, game, name: str, *args, **kwargs):
        if self._orders_left <= 0:
            return None
        try:
            value = getattr(game, name)(*args, **kwargs)
        except CrusaderError as exc:
            self.refused += 1
            return None
        self.accepted += 1
        self._orders_left -= 1
        self.pending.append(name)
        return value

    def resolved(self, result):
        results = result.get("results") if isinstance(result, dict) else None
        if isinstance(results, list) and len(results) == len(self.pending):
            for index, (name, item) in enumerate(zip(self.pending, results)):
                target = self.effective if item.get("ok") is True else self.execution_refused
                target[name] = target.get(name, 0) + 1
                if (index in self._contest_hooks and item.get("ok") is False
                        and str(item.get("error", "")).startswith("contested")):
                    self._contest_hooks[index]()
        self.pending.clear()
        self._contest_hooks.clear()
        events = result.get("events") if isinstance(result, dict) else None
        if isinstance(events, list):
            for ev in events:
                if isinstance(ev, dict) and ev.get("type") == "order_stalled":
                    tid = ev.get("target_id")
                    if isinstance(tid, int):
                        self._stalled_targets.add(tid)

    # ---- Unit extraction (works under both full units and >100 unit_groups) ----
    def _own_units(self, state: dict) -> list[dict]:
        units = [u for u in state.get("units", []) if u.get("owner") == self.player]
        if units:
            return units
        expanded = []
        for g in state.get("unit_groups", []):
            kind = g.get("type")
            gx, gy = g.get("x"), g.get("y")
            for uid in g.get("unit_ids", []):
                expanded.append({"id": uid, "owner": self.player, "type": kind, "x": gx, "y": gy})
        return expanded

    def _sync_pools(self, own_units: list[dict]) -> None:
        live_by_id = {u["id"]: u for u in own_units if "id" in u}
        for pool in self.pools.values():
            pool.intersection_update(live_by_id)
        assigned = set().union(*self.pools.values())
        cfg = self.config
        for u in own_units:
            uid = u.get("id")
            kind = u.get("type")
            if uid is None or uid in assigned or kind == "lord":
                continue
            if kind == "engineer":
                self.pools["engineers"].add(uid)
            elif kind == cfg.garrison_unit and len(self.pools["garrison"]) < cfg.garrison_total:
                self.pools["garrison"].add(uid)
            elif kind == cfg.def_unit and len(self.pools["home_guard"]) < cfg.def_total:
                self.pools["home_guard"].add(uid)
            elif cfg.raid_size > 0 and kind == cfg.raid_unit and len(self.pools["raiders"]) < cfg.raid_size:
                self.pools["raiders"].add(uid)
            elif kind == cfg.attack_unit:
                self.pools["assault_wave"].add(uid)
            else:
                self.pools["assault_wave"].add(uid)

    # ---- Loop 1: Popularity, Tax & Rations Controller ----
    def _economy_policy(self, game, state: dict) -> None:
        cfg = self.config
        pop = state.get("popularity")
        tax = state.get("tax")
        rations = state.get("rations")
        stock = state.get("stock") or {}
        food = sum(stock.get(f, 0) for f in ("apples", "cheese", "meat", "bread"))

        if isinstance(pop, (int, float)) and isinstance(tax, int):
            if pop < cfg.critical_popularity:
                desired_tax = max(cfg.taxes_min, tax - 2)
            elif pop < cfg.lowest_popularity:
                desired_tax = max(cfg.taxes_min, tax - 1)
            elif pop >= cfg.highest_popularity:
                desired_tax = min(cfg.taxes_max, tax + 1)
            else:
                desired_tax = tax
            if desired_tax != tax:
                self.order(game, "set_tax", desired_tax)

        if rations is not None:
            if food <= 0:
                desired_rations = "none"
            elif cfg.double_rations_food > 0 and food >= cfg.double_rations_food and isinstance(pop, (int, float)) and pop < cfg.highest_popularity:
                desired_rations = "double"
            elif isinstance(pop, (int, float)) and pop < cfg.lowest_popularity and food >= 20:
                desired_rations = "extra"
            else:
                desired_rations = "normal"
            if desired_rations != rations:
                self.order(game, "set_rations", desired_rations)

        buildings = state.get("buildings", [])
        if any(b.get("type") == "market" for b in buildings):
            if stock.get("wood", 0) > cfg.sell_surplus_wood:
                self.order(game, "trade", "wood", -20)
            if stock.get("stone", 0) > cfg.sell_surplus_stone:
                self.order(game, "trade", "stone", -10)

    # ---- Loop 2: Economy & Castle Blueprint Builder ----
    def _builder_step(self, game, state: dict, keep: dict | None) -> None:
        cfg = self.config
        buildings = state.get("buildings", [])
        counts: dict[str, int] = {}
        for b in buildings:
            bt = b.get("type")
            if bt:
                counts[bt] = counts.get(bt, 0) + 1

        # Repair damaged towers / gatehouses if hp is visible
        if cfg.repair_damaged:
            for b in buildings:
                hp, max_hp = b.get("hp"), b.get("max_hp")
                if (b.get("type") in ("lookout_tower", "perimeter_tower", "defense_turret",
                                      "square_tower", "round_tower", "gatehouse", "large_gatehouse")
                        and isinstance(hp, int) and isinstance(max_hp, int) and 0 < hp < max_hp):
                    self.order(game, "repair", b["id"])
                    if self._orders_left <= 0:
                        return

        near = (keep["x"] + 3, keep["y"] + 3) if keep else None

        def try_build(kind: str, target_near=None) -> bool:
            if self._orders_left <= 0:
                return False
            pt = target_near or near
            try:
                sites = (game.find_sites(kind, limit=1, near_x=pt[0], near_y=pt[1])
                         if pt else game.find_sites(kind, limit=1))
            except TypeError:
                sites = game.find_sites(kind, limit=1, near=pt) if pt else game.find_sites(kind, limit=1)
            except CrusaderError:
                return False
            if not sites:
                return False
            return self.order(game, "build", kind, sites[0]["x"], sites[0]["y"]) is not None

        # Core economy essentials
        if counts.get("granary", 0) == 0:
            try_build("granary")
        pop = state.get("population", 8)
        housing = state.get("housing", 8)
        desired_wood = min(cfg.max_woodcutters, max(1, pop // max(1, cfg.pop_per_woodcutter)))
        desired_farms = min(cfg.max_farms, max(1, pop // max(1, cfg.pop_per_farm)))
        if counts.get("woodcutter", 0) < desired_wood:
            try_build("woodcutter")
        if counts.get(cfg.farm_type, 0) < desired_farms:
            try_build(cfg.farm_type)
        if housing - pop <= 2 and counts.get("hovel", 0) < cfg.max_hovels:
            try_build("hovel")
        if cfg.build_market and counts.get("market", 0) == 0:
            try_build("market")

        # Military infrastructure
        if cfg.use_mercenaries and counts.get("mercenary_post", 0) == 0:
            try_build("mercenary_post")
        if cfg.build_engineers_guild and counts.get("engineers_guild", 0) == 0:
            try_build("engineers_guild")

        # Castle blueprint: wall ring + towers
        if cfg.build_ring and keep and not self._ring_attempted and self._orders_left >= 4:
            cx, cy = keep["x"] + 3, keep["y"] + 3
            r = cfg.ring_radius
            for x1, y1, x2, y2 in (
                (cx - r, cy - r, cx + r, cy - r),
                (cx - r, cy + r, cx + r, cy + r),
                (cx - r, cy - r + 1, cx - r, cy + r - 1),
                (cx + r, cy - r + 1, cx + r, cy + r - 1),
            ):
                if self.order(game, "build_wall", x1, y1, x2, y2, kind="wall", partial=True) is not None:
                    # A contested side is refused whole: try the ring again rather than leave that side open.
                    self.on_contested(lambda: setattr(self, "_ring_attempted", False))
            self._ring_attempted = True

        if cfg.tower_count > 0 and keep and counts.get(cfg.tower_type, 0) < cfg.tower_count:
            cx, cy = keep["x"] + 3, keep["y"] + 3
            offsets = ((-5, -5), (5, 5), (-5, 5), (5, -5))
            idx = counts.get(cfg.tower_type, 0) % len(offsets)
            dx, dy = offsets[idx]
            try_build(cfg.tower_type, (cx + dx, cy + dy))

    # ---- Loop 3: Recruitment into Role Pools ----
    def _recruit_step(self, game, state: dict) -> None:
        cfg = self.config
        gold = state.get("gold", 0)
        idle = state.get("idle_peasants", 0)
        if gold < cfg.recruit_gold_threshold or idle <= 0 or self._orders_left <= 0:
            return
        buildings = {b.get("type") for b in state.get("buildings", [])}

        def recruit_kind(kind: str, want: int) -> None:
            nonlocal gold, idle
            if want <= 0 or idle <= 0 or self._orders_left <= 0:
                return
            if kind == "engineer" and "engineers_guild" not in buildings:
                return
            if kind in ("arabian_swordsman", "arabian_archer", "slave", "slinger", "assassin", "horse_archer", "fire_thrower") and "mercenary_post" not in buildings:
                return
            cost = cfg.unit_costs.get(kind, 80)
            n = min(want, idle, gold // max(1, cost), 10)
            if n > 0 and self.order(game, "recruit", kind, n) is not None:
                gold -= n * cost
                idle -= n

        if len(self.pools["garrison"]) < cfg.garrison_total:
            recruit_kind(cfg.garrison_unit, cfg.garrison_total - len(self.pools["garrison"]))
        if len(self.pools["home_guard"]) < cfg.def_total:
            recruit_kind(cfg.def_unit, cfg.def_total - len(self.pools["home_guard"]))
        if cfg.siege_engine and len(self.pools["engineers"]) < cfg.siege_engineers:
            recruit_kind("engineer", cfg.siege_engineers - len(self.pools["engineers"]))
        if cfg.raid_size > 0 and len(self.pools["raiders"]) < cfg.raid_size:
            recruit_kind(cfg.raid_unit, cfg.raid_size - len(self.pools["raiders"]))
        if len(self.pools["assault_wave"]) < cfg.attack_size * 2:
            recruit_kind(cfg.attack_unit, min(10, cfg.attack_size))

    # ---- Loop 4a: Defense & Garrison ----
    def _defense_step(self, game, state: dict, keep: dict | None) -> None:
        buildings = state.get("buildings", [])
        towers = [b for b in buildings if b.get("type") == self.config.tower_type]
        garrison = sorted(self.pools["garrison"])
        if garrison and towers and self.turn % 4 == 0:
            for k, tower in enumerate(towers):
                ids = garrison[k::len(towers)]
                if ids:
                    self.order(game, "move", ids, tower["x"] + 1, tower["y"] + 1)

        if not keep or not self.pools["home_guard"]:
            return
        kx, ky = keep["x"] + 3, keep["y"] + 3
        visible_enemies = [
            u for u in state.get("units", [])
            if u.get("owner") not in (None, 0, self.player) and isinstance(u.get("x"), int) and isinstance(u.get("y"), int)
        ]
        near_threats = [u for u in visible_enemies if _dist2(u["x"], u["y"], kx, ky) <= 625]
        if near_threats:
            closest = min(near_threats, key=lambda u: _dist2(u["x"], u["y"], kx, ky))
            self.order(game, "attack", sorted(self.pools["home_guard"]), closest["id"])

    # ---- Loop 4b: Thresholded Raid & Siege Wave Dispatch ----
    def _offense_step(self, game, state: dict, keep: dict | None) -> None:
        if state.get("peace_ticks_left", 0) > 0 or self._orders_left <= 0:
            return
        cfg = self.config
        dots = [d for d in state.get("minimap", []) if d[2] not in (0, self.player)]
        visible_enemies = [u for u in state.get("units", []) if u.get("owner") not in (None, 0, self.player)]
        enemy_walls = (state.get("enemy") or {}).get("walls") or []

        # Scout enemy position if no enemy units are currently visible
        lord_target = next((u for u in visible_enemies if u.get("type") == "lord"), None)
        if lord_target is None and dots and (len(self.pools["assault_wave"]) >= cfg.attack_size or len(self.pools["raiders"]) >= max(1, cfg.raid_size)):
            sx, sy, _ = dots[self.turn % len(dots)]
            try:
                view = game.look(sx, sy)
                visible_enemies = [u for u in view.get("units", []) if u.get("owner") not in (None, 0, self.player)]
                lord_target = next((u for u in visible_enemies if u.get("type") == "lord"), None)
                enemy_walls = (view.get("enemy") or {}).get("walls") or enemy_walls
            except CrusaderError:
                pass

        # Raid pool dispatch
        if cfg.raid_size > 0 and len(self.pools["raiders"]) >= cfg.raid_size:
            raiders = sorted(self.pools["raiders"])
            target = next((u for u in visible_enemies if u.get("type") != "lord"), lord_target)
            if target is not None:
                self.order(game, "attack", raiders, target["id"])
            elif dots:
                rx, ry, _ = dots[self.turn % len(dots)]
                self.order(game, "move", raiders, rx, ry)

        # Siege engine construction when walled or stalled
        if cfg.siege_engine and keep and len(self.pools["engineers"]) >= max(1, cfg.siege_engineers):
            if enemy_walls or self._stalled_targets:
                ex, ey = keep["x"] + 8, keep["y"] + 8
                self.order(game, "build_siege", sorted(self.pools["engineers"]), cfg.siege_engine, ex, ey)

        # Main assault wave dispatch
        if len(self.pools["assault_wave"]) >= cfg.attack_size:
            wave = sorted(self.pools["assault_wave"])
            if lord_target is not None and lord_target["id"] in self._stalled_targets and enemy_walls:
                wx, wy = enemy_walls[0][0], enemy_walls[0][1]
                self.order(game, "attack_wall", wave, wx, wy)
            elif lord_target is not None:
                self.order(game, "attack", wave, lord_target["id"])
            elif enemy_walls:
                wx, wy = enemy_walls[0][0], enemy_walls[0][1]
                self.order(game, "attack_wall", wave, wx, wy)
            elif visible_enemies:
                self.order(game, "attack", wave, visible_enemies[0]["id"])
            elif dots:
                tx, ty, _ = dots[self.turn % len(dots)]
                self.order(game, "move", wave, tx, ty)

    def step(self, game) -> None:
        try:
            state = game.state()
            self._orders_left = int(state.get("orders_remaining", state.get("order_cap", 12)))
            own_units = self._own_units(state)
            self._sync_pools(own_units)
            keep = next((b for b in state.get("buildings", []) if b.get("type") == "keep"), None)

            # Priority order: emergency defense -> popularity/tax -> economy/castle -> recruit -> offense
            self._defense_step(game, state, keep)
            self._economy_policy(game, state)
            self._builder_step(game, state, keep)
            self._recruit_step(game, state)
            self._offense_step(game, state, keep)
        finally:
            self.turn += 1
