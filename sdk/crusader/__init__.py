"""Standard-library client for the lockstep Crusader bridge."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import http.client
from urllib.parse import urlsplit
from typing import Any, Iterable, Sequence

__all__ = ["Game", "CrusaderError"]

UnitIds = Iterable[int] | None
"""Unit ids to order; `None` means the units currently selected on screen (parity tasks, after `select`)."""
Point = Sequence[int]
"""A tile as `(x, y)` or `[x, y]`."""


class CrusaderError(Exception):
    """A structured bridge or HTTP error."""

    def __init__(self, message: str, *, status: int | None = None,
                 stage: str | None = None, raw_body: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.stage = stage
        self.raw_body = raw_body


_timeout = ContextVar("bridge_timeout", default=600)


@contextmanager
def request_timeout(seconds):
    """Limit bridge I/O for this execution context, including proxied calls."""
    token = _timeout.set(seconds)
    try:
        yield
    finally:
        _timeout.reset(token)


class Game:
    """Persistent connection to a bridge for one player."""

    def __init__(self, url: str, token: str | None = None) -> None:
        self.url = url.rstrip("/")
        self.token = token
        parsed = urlsplit(self.url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("url must be an http or https URL")
        self._parsed = parsed
        self._connection = None

    @classmethod
    def connect(cls, url: str | None = None, token: str | None = None) -> Game:
        return cls(url or os.environ.get("CRUSADER_URL", "http://game:8000"),
                   token if token is not None else os.environ.get("CRUSADER_TOKEN"))

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _request(self, method: str, path: str, args: dict | None = None,
                 token: str | None = None) -> Any:
        headers = {"Content-Type": "application/json"}
        auth = token if token is not None else self.token
        if auth is not None:
            headers["Authorization"] = f"Bearer {auth}"
        body = None if args is None else json.dumps(args).encode()
        for attempt in range(2):
            timeout = _timeout.get()
            if self._connection is not None and self._connection.timeout != timeout:
                self.close()
            if self._connection is None:
                cls = http.client.HTTPSConnection if self._parsed.scheme == "https" else http.client.HTTPConnection
                self._connection = cls(self._parsed.hostname, self._parsed.port, timeout=timeout)
            try:
                self._connection.request(method, self._parsed.path.rstrip("/") + path, body, headers)
                response = self._connection.getresponse()
                raw = response.read().decode("utf-8", errors="replace")
                break
            except http.client.RemoteDisconnected:
                self.close()
                if attempt:
                    raise
        try:
            out = json.loads(raw)
            valid_json = True
        except (ValueError, TypeError):
            out = None
            valid_json = False
        if response.status >= 400 or (isinstance(out, dict) and "error" in out):
            error = out.get("error") if isinstance(out, dict) else None
            stage = out.get("stage") if isinstance(out, dict) else None
            if isinstance(error, dict):
                stage = error.get("stage", stage)
                error = error.get("message", str(error))
            raise CrusaderError(str(error or raw or response.reason), status=response.status,
                                stage=stage, raw_body=raw)
        if not valid_json:
            raise CrusaderError("Invalid bridge response", status=response.status, raw_body=raw)
        return out.get("result", out) if isinstance(out, dict) else out

    def _call(self, cmd: str, **args: Any) -> Any:
        return self._request("POST", f"/api/{cmd}", args)

    def health(self) -> Any:
        return self._request("GET", "/health")

    def commands(self, format: str = "compact") -> Any:
        return self._call("commands", format=format)

    def reset(self, scenario: str | None = None, seed: int | None = None,
              admin_token: str | None = None) -> Any:
        args = {k: v for k, v in (("scenario", scenario), ("seed", seed)) if v is not None}
        return self._request("POST", "/reset", args, token=admin_token)

    # Reading the game.

    def state(self) -> dict:
        """Returns this player's view of the game.

        Returns:
            A dict with at least tick, month, ticks_left, gold, popularity, population, housing, tax, rations,
            stock, buildings and units; tasks add more keys (enemy, allies, lord_alive, game_over, ...) as their
            reference describes. In PvP, select from own_units and target enemy_units.
            self_player and own_lord_id identify your side. Only a visible enemy lord has
            an enemy_lord_id. These fields also appear in look() views.
        """
        return self._call("state")

    def ascii_map(self, x0: int | None = None, y0: int | None = None,
                  x1: int | None = None, y1: int | None = None) -> str:
        args = {k: v for k, v in (("x0", x0), ("y0", y0), ("x1", x1), ("y1", y1)) if v is not None}
        return self._call("ascii_map", **args)

    map = ascii_map

    def find_sites(self, building: str, limit: int = 5, near_x: int | None = None,
                   near_y: int | None = None, *, near: Point | None = None) -> list:
        if near is not None:
            if near_x is not None or near_y is not None:
                raise ValueError("use near or near_x/near_y, not both")
            near_x, near_y = near
        return self._call("find_sites", building=building, limit=limit, near_x=near_x, near_y=near_y)

    def nearest_legal_point(self, x: int, y: int) -> dict:
        """Closest PvP own-half coordinate as {x, y}. Ignores terrain and footprints."""
        return self._call("nearest_legal_point", x=x, y=y)

    def look(self, x: int, y: int) -> Any:
        """Centres the camera on a tile (parity tasks).

        Args:
            x: Tile column.
            y: Tile row.

        Returns:
            The view now on screen: its centre and, per row, `[y, x0, x1]`.
        """
        return self._call("look", x=x, y=y)

    def select(self, unit_ids: Iterable[int]) -> Any:
        """Selects some of your soldiers on screen (parity tasks).

        Follow with an order whose unit_ids is None to order the selection.

        Args:
            unit_ids: Ids of your own soldiers that are on screen.

        Returns:
            The bridge's result for the selection.
        """
        return self._call("select", unit_ids=list(unit_ids))

    def events(self, since: int = 0, limit: int = 50) -> Any:
        return self._call("events", since=since, limit=limit)

    def report(self, page: str) -> Any:
        """Reads one page of the scribe's book (sdk_level 6).

        Args:
            page: "popularity", "fear", "religion", "army", "food", "population", "stores", "weapons" or "merit".

        Returns:
            What the page shows.
        """
        return self._call("report", page=page)

    def building_info(self, building_id: int) -> Any:
        """Returns what one of your buildings' panel shows (sdk_level 6).

        Args:
            building_id: Id from `state()["buildings"]`.

        Returns:
            The panel's contents.
        """
        return self._call("building_info", building_id=building_id)

    # Town and economy.

    def build(self, building: str, x: int, y: int) -> Any:
        """Places a building.

        Args:
            building: Building type, e.g. "wheat_farm", "mangonel" (on a tower), "brazier" (on a wall).
            x: Column of the footprint's top-left tile.
            y: Row of the footprint's top-left tile.

        Returns:
            The bridge's result for the build. In a two-seat match a placement is provisional: ``{"queued": true}`` now, then the turn's result says
            whether it was built or refused. If both seats claim a tile in one slice, the seat with priority that slice
            (seat 1 on even slices, seat 2 on odd) keeps it and the other order is refused as ``contested``; it still
            used an order slot. Check each result's ``ok`` before trusting its costs or notes.

        Raises:
            CrusaderError: The game would not place it there, or it costs more than you have.
        """
        return self._call("build", building=building, x=x, y=y)

    def build_wall(self, x1: int, y1: int, x2: int, y2: int, kind: str = "wall", partial: bool = False) -> Any:
        """Builds a straight line of wall from one tile to another.

        Args:
            x1: Column of the first tile.
            y1: Row of the first tile.
            x2: Column of the last tile.
            y2: Row of the last tile.
            kind: "wall", "low_wall", "stairs" or another kind the task reference lists.
            partial: If True, build maximal valid contiguous segments and skip blocked tiles.

        Returns:
            The bridge's result, including the estimated stone cost. In a two-seat match a placement is provisional: ``{"queued": true}`` now, then the turn's result says
            whether it was built or refused. If both seats claim a tile in one slice, the seat with priority that slice
            (seat 1 on even slices, seat 2 on odd) keeps it and the other order is refused as ``contested``; it still
            used an order slot. Check each result's ``ok`` before trusting its costs or notes. A partial line is one order: if
            any of its segments is contested, the whole line is refused.
        """
        args: dict[str, Any] = {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "kind": kind}
        if partial:
            args["partial"] = True
        return self._call("build_wall", **args)

    def demolish(self, building_id: int) -> Any:
        """Demolishes one of your buildings (not the keep); nothing is refunded.

        Args:
            building_id: Id from `state()["buildings"]`.

        Returns:
            The bridge's result.
        """
        return self._call("demolish", building_id=building_id)

    def set_tax(self, level: int) -> Any:
        """Sets the tax level.

        Args:
            level: -3..8; negative is a bribe, 0 no tax, 1..8 heavier taxes.

        Returns:
            The bridge's result.
        """
        return self._call("set_tax", level=level)

    def set_rations(self, level: str) -> Any:
        """Sets food rations.

        Args:
            level: "none", "half", "normal", "extra" or "double".

        Returns:
            The bridge's result.
        """
        return self._call("set_rations", level=level)

    def trade(self, good: str, qty: int) -> Any:
        """Buys or sells at your market.

        Args:
            good: Good name, e.g. "wood", "bows".
            qty: Amount to buy (positive) or sell (negative); real-game tasks trade in multiples of 5.

        Returns:
            The bridge's result.
        """
        return self._call("trade", good=good, qty=qty)

    def repair(self, building_id: int) -> Any:
        """Repairs a damaged tower or gatehouse for the game's wood and stone (sdk_level 4).

        Args:
            building_id: Id of your damaged building.

        Returns:
            The bridge's result.
        """
        return self._call("repair", building_id=building_id)

    def set_building_active(self, building_id: int, active: bool) -> Any:
        """Puts every building of yours of that type to sleep or wakes them (sdk_level 4).

        Args:
            building_id: Id of one building of the type.
            active: True wakes, False sleeps.

        Returns:
            The bridge's result.
        """
        return self._call("set_building_active", building_id=building_id, active=active)

    def set_workshop_product(self, building_id: int, weapon: str) -> Any:
        """Chooses what a workshop makes (sdk_level 4).

        Args:
            building_id: Id of a fletcher, poleturner or blacksmith.
            weapon: "bows" or "crossbows", "spears" or "pikes", "maces" or "swords".

        Returns:
            The bridge's result.
        """
        return self._call("set_workshop_product", building_id=building_id, weapon=weapon)

    def set_food_allowed(self, food: str, allowed: bool) -> Any:
        """Lets your people eat a food from the granary, or stops them (sdk_level 4).

        Args:
            food: Food name, e.g. "apples".
            allowed: True to allow, False to forbid.

        Returns:
            The bridge's result.
        """
        return self._call("set_food_allowed", food=food, allowed=allowed)

    # Army.

    def recruit(self, unit: str, count: int = 1) -> Any:
        """Recruits soldiers, mercenaries, engineers, laddermen, tunnelers or monks.

        Args:
            unit: Unit type, e.g. "archer", "arabian_swordsman", "engineer".
            count: How many.

        Returns:
            The bridge's result (the new unit ids where the task reports them).

        Raises:
            CrusaderError: Not enough gold, weapons or idle peasants, or no building that recruits it.
        """
        return self._call("recruit", unit=unit, count=count)

    def move(self, unit_ids: UnitIds, x: int, y: int, waypoints: Iterable[Point] | None = None) -> Any:
        """Sends soldiers to a tile as one group.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection (parity tasks).
            x: Target column.
            y: Target row.
            waypoints: Intermediate [x, y] markers walked in order before (x, y) (tasks that offer them).

        Returns:
            The bridge's result.
        """
        ids = None if unit_ids is None else list(unit_ids)
        if waypoints is None:
            return self._call("move", unit_ids=ids, x=x, y=y)
        return self._call("move", unit_ids=ids, x=x, y=y, waypoints=[list(p) for p in waypoints])

    def attack(self, unit_ids: UnitIds, target_id: int) -> Any:
        """Orders soldiers to attack one enemy unit (or the enemy lord).

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.
            target_id: In PvP use enemy_lord_id or an id from enemy_units.

        Returns:
            Check converted_to_move in PvP. If true, the group only moves toward
            the target. Split melee from ranged or order another attack closer.
        """
        return self._call("attack", unit_ids=None if unit_ids is None else list(unit_ids), target_id=target_id)

    def attack_building(self, unit_ids: UnitIds, building_id: int) -> Any:
        """Orders soldiers to attack one enemy building.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.
            building_id: Enemy building id.

        Returns:
            The bridge's result.
        """
        return self._call("attack_building", unit_ids=None if unit_ids is None else list(unit_ids), building_id=building_id)

    # The unit panel's buttons and orders (sdk_level 2; tasks that offer them say so).

    def set_stance(self, unit_ids: UnitIds, stance: str) -> Any:
        """Sets soldiers' stance.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.
            stance: "stand_ground", "defensive" or "aggressive".

        Returns:
            The bridge's result.
        """
        return self._call("set_stance", unit_ids=None if unit_ids is None else list(unit_ids), stance=stance)

    def stop(self, unit_ids: UnitIds) -> Any:
        """Stops soldiers where they are.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.

        Returns:
            The bridge's result.
        """
        return self._call("stop", unit_ids=None if unit_ids is None else list(unit_ids))

    def disband(self, unit_ids: UnitIds) -> Any:
        """Sends soldiers back to the campfire as peasants; nothing is refunded.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.

        Returns:
            The bridge's result.
        """
        return self._call("disband", unit_ids=None if unit_ids is None else list(unit_ids))

    def patrol(self, unit_ids: UnitIds, points: Iterable[Point]) -> Any:
        """Has soldiers walk markers in order and back, over and over.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.
            points: 1..9 [x, y] markers.

        Returns:
            The bridge's result.
        """
        return self._call("patrol", unit_ids=None if unit_ids is None else list(unit_ids), points=[list(p) for p in points])

    def attack_ground(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Has ranged soldiers keep shooting at a tile.

        Args:
            unit_ids: Your ranged soldiers' ids, or None for the on-screen selection.
            x: Target column.
            y: Target row.

        Returns:
            The bridge's result.
        """
        return self._call("attack_ground", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def attack_wall(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Orders soldiers to attack an enemy wall tile. Ranged-only groups cannot attack walls.

        Args:
            unit_ids: Your soldiers' ids, or None for the on-screen selection.
            x: Wall tile column.
            y: Wall tile row.

        Returns:
            The bridge's result.
        """
        return self._call("attack_wall", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    # Siege engines (sdk_level 3; tasks that offer them say so).

    def build_siege(self, engineer_ids: UnitIds, engine: str, x: int, y: int) -> Any:
        """Has engineers put up a siege tent that becomes an engine.

        Args:
            engineer_ids: Your engineers' ids, or None for the on-screen selection.
            engine: "catapult", "trebuchet", "battering_ram", "siege_tower", "portable_shield" or "fire_ballista".
            x: Column of the tent's top-left tile.
            y: Row of the tent's top-left tile.

        Returns:
            The bridge's result. In a two-seat match a placement is provisional: ``{"queued": true}`` now, then the turn's result says
            whether it was built or refused. If both seats claim a tile in one slice, the seat with priority that slice
            (seat 1 on even slices, seat 2 on odd) keeps it and the other order is refused as ``contested``; it still
            used an order slot. Check each result's ``ok`` before trusting its costs or notes.
        """
        return self._call("build_siege", engineer_ids=None if engineer_ids is None else list(engineer_ids), engine=engine, x=x, y=y)

    def man(self, engineer_ids: UnitIds, engine_id: int) -> Any:
        """Crews one of your engines that is short of crew.

        Args:
            engineer_ids: Your engineers' ids, or None for the on-screen selection.
            engine_id: The engine's unit id (or a mounted mangonel or ballista).

        Returns:
            The bridge's result.
        """
        return self._call("man", engineer_ids=None if engineer_ids is None else list(engineer_ids), engine_id=engine_id)

    def unman(self, engine_id: int) -> Any:
        """Takes an engine's crew off; it then takes no orders.

        Args:
            engine_id: The engine's unit id.

        Returns:
            The bridge's result.
        """
        return self._call("unman", engine_id=engine_id)

    def buy_ammo(self, engine_id: int) -> Any:
        """Buys 20 shots for a catapult or trebuchet for 10 stone.

        Args:
            engine_id: The engine's unit id.

        Returns:
            The bridge's result.
        """
        return self._call("buy_ammo", engine_id=engine_id)

    def throw_cow(self, engine_id: int, x: int, y: int) -> Any:
        """Has a catapult or trebuchet throw one of your cows at a tile.

        Args:
            engine_id: The engine's unit id.
            x: Target column.
            y: Target row.

        Returns:
            The bridge's result.
        """
        return self._call("throw_cow", engine_id=engine_id, x=x, y=y)

    def set_ladder(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Has laddermen raise ladders against an enemy wall tile.

        Args:
            unit_ids: Your laddermen's ids, or None for the on-screen selection.
            x: Wall tile column.
            y: Wall tile row.

        Returns:
            The bridge's result.
        """
        return self._call("set_ladder", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def dig_tunnel(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Has tunnelers dig from an entrance towards the enemy.

        Args:
            unit_ids: Your tunnelers' ids, or None for the on-screen selection.
            x: Column of the entrance's top-left tile.
            y: Row of the entrance's top-left tile.

        Returns:
            The bridge's result.
        """
        return self._call("dig_tunnel", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    # Castle defences (sdk_level 5).

    def set_gate(self, building_id: int, open: bool) -> Any:
        """Opens or closes a gatehouse or drawbridge.

        Args:
            building_id: Id of your gatehouse or drawbridge.
            open: True opens, False closes.

        Returns:
            The bridge's result.
        """
        return self._call("set_gate", building_id=building_id, open=open)

    def plan_moat(self, x1: int, y1: int, x2: int, y2: int, dig: bool = True) -> Any:
        """Marks a moat line, or removes the plan.

        Args:
            x1: Column of the first tile.
            y1: Row of the first tile.
            x2: Column of the last tile.
            y2: Row of the last tile.
            dig: True marks tiles to dig, False removes the plan.

        Returns:
            The bridge's result.
        """
        return self._call("plan_moat", x1=x1, y1=y1, x2=x2, y2=y2, dig=dig)

    def dig_moat(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Has diggers dig out a planned moat tile.

        Args:
            unit_ids: Your diggers' ids, or None for the on-screen selection.
            x: Planned tile column.
            y: Planned tile row.

        Returns:
            The bridge's result.
        """
        return self._call("dig_moat", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def fill_moat(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Has diggers fill an enemy's dug moat tile back to land.

        Args:
            unit_ids: Your diggers' ids, or None for the on-screen selection.
            x: Moat tile column.
            y: Moat tile row.

        Returns:
            The bridge's result.
        """
        return self._call("fill_moat", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def delete_wall(self, x: int, y: int) -> Any:
        """Deletes one of your wall tiles.

        Args:
            x: Wall tile column.
            y: Wall tile row.

        Returns:
            The bridge's result.
        """
        return self._call("delete_wall", x=x, y=y)

    def light_pitch(self, unit_ids: UnitIds, x: int, y: int) -> Any:
        """Has archers beside a brazier shoot a burning arrow into your pitch ditch tile.

        Args:
            unit_ids: Your archers' ids, or None for the on-screen selection.
            x: Pitch tile column.
            y: Pitch tile row.

        Returns:
            The bridge's result.
        """
        return self._call("light_pitch", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def oil_duty(self, engineer_ids: UnitIds, smelter_id: int) -> Any:
        """Has engineers work an oil smelter.

        Args:
            engineer_ids: Your engineers' ids, or None for the on-screen selection.
            smelter_id: Id of your oil smelter.

        Returns:
            The bridge's result.
        """
        return self._call("oil_duty", engineer_ids=None if engineer_ids is None else list(engineer_ids), smelter_id=smelter_id)

    # Allies (sdk_level 6).

    def ally_order(self, ally: int, order: str, target: int | None = None) -> Any:
        """Asks an ally to attack, defend or cancel.

        Args:
            ally: The ally's player number.
            order: "attack", "defend" or "cancel".
            target: Enemy player number for "attack".

        Returns:
            The bridge's result.
        """
        return self._call("ally_order", ally=ally, order=order, target=target)

    def ally_send_goods(self, ally: int, good: str, qty: int) -> Any:
        """Gives an ally goods or gold.

        Args:
            ally: The ally's player number.
            good: Good name or "gold".
            qty: Amount, a multiple of 5.

        Returns:
            The bridge's result.
        """
        return self._call("ally_send_goods", ally=ally, good=good, qty=qty)

    def ally_request_goods(self, ally: int, good: str, qty: int) -> Any:
        """Asks an ally for goods; refused at once if the ally will not give them.

        Args:
            ally: The ally's player number.
            good: Good name or "gold".
            qty: Amount, a multiple of 5.

        Returns:
            The bridge's result.
        """
        return self._call("ally_request_goods", ally=ally, good=good, qty=qty)

    def ally_answer(self, ally: int, accept: bool) -> Any:
        """Answers an ally's goods request (shown in `state()["allies"]["panel"]`).

        Args:
            ally: The ally's player number.
            accept: True sends the goods, False refuses.

        Returns:
            The bridge's result.
        """
        return self._call("ally_answer", ally=ally, accept=accept)

    # Game time.

    def end_turn(self, max_ticks: int = 200) -> dict:
        """Submits this player's turn in a referee match and waits for the next one.

        Args:
            max_ticks: Most game ticks to wait before the next turn. In a match it only sets how far time moves;
                the other seat's order cap for the slice is fixed when the slice opens.

        Returns:
            The bridge's result for the turn (what was accepted, refused and happened). Each entry of
            ``results`` has ``ok``, ``cmd``, ``queue_order`` (its place in your own queue) and ``result``, or
            ``error`` when refused, including placements refused as ``contested``. After a contest your other orders
            are recalculated without the lost ones, so one that depended on them (a sale of all remaining stock below 5
            that a lost wall's reservation made exact) can also come back refused.
        """
        return self._call("end_turn", max_ticks=max_ticks)
