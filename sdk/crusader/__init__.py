"""Play Stronghold Crusader through bench-bridge.

`crusader-sdk` is a thin, standard-library-only client for the bench-bridge REST API (`POST /api/<cmd>`). Every
method sends one command and returns the bridge's `result` as plain JSON data (dicts, lists, strings, numbers).
The same commands are also served as MCP tools at `/mcp`.

Which commands a task offers depends on its `sdk_level` and command allowlist: a command the task does not offer,
or one the game would not allow, raises `CrusaderError` with the reason. The task's own reference (installed at
`/bench/docs` in the agent image) lists what it offers and every argument's legal values.

Typical usage:

    from crusader import Game, CrusaderError

    g = Game.connect()                 # $CRUSADER_URL or http://game:8000
    s = g.state()
    g.build("wheat_farm", x=218, y=231)
    g.advance(800)                     # single-player tasks; referee matches use g.end_turn()
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Iterable, Sequence

__all__ = ["Game", "CrusaderError"]

UnitIds = Iterable[int] | None
"""Unit ids to order; `None` means the units currently selected on screen (parity tasks, after `select`)."""
Point = Sequence[int]
"""A tile as `(x, y)` or `[x, y]`."""


class CrusaderError(Exception):
    """The game or the bridge rejected a command; the message says why."""


class Game:
    """A connection to one game's bench-bridge.

    In a referee (model-vs-model) match each seat has its own token and sees only its own view.

    Attributes:
        url: Base URL of the bridge, without a trailing slash.
        token: Bearer token sent with every command, or None for tasks that need none.
    """

    def __init__(self, url: str, token: str | None = None) -> None:
        """Creates a client; no request is sent until the first command.

        Args:
            url: Base URL of the bridge, e.g. "http://game:8000".
            token: Bearer token for referee matches; None sends no Authorization header.
        """
        self.url = url.rstrip("/")
        self.token = token

    @classmethod
    def connect(cls, url: str | None = None, token: str | None = None) -> Game:
        """Creates a client from arguments or the environment.

        Args:
            url: Bridge URL; defaults to $CRUSADER_URL, else "http://game:8000".
            token: Bearer token; defaults to $CRUSADER_TOKEN (unset means no token).

        Returns:
            A `Game` client.
        """
        return cls(url or os.environ.get("CRUSADER_URL", "http://game:8000"),
                   token if token is not None else os.environ.get("CRUSADER_TOKEN"))

    def _call(self, cmd: str, **args: Any) -> Any:
        """Sends one command and returns its result.

        Args:
            cmd: Command name, the last part of `/api/<cmd>`.
            **args: The command's JSON arguments.

        Returns:
            The `result` field of the bridge's reply.

        Raises:
            CrusaderError: The bridge refused the command (HTTP error), or a slow command failed after its 200
                status was sent.
            urllib.error.URLError: The bridge could not be reached.
        """
        headers = {"Content-Type": "application/json"}
        if self.token is not None:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(f"{self.url}/api/{cmd}", data=json.dumps(args).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                out = json.load(r)  # slow commands stream keepalive spaces, then the JSON
        except urllib.error.HTTPError as e:
            raise CrusaderError(json.load(e).get("error", str(e))) from None
        if "error" in out:  # a slow command that failed after the 200 was sent
            raise CrusaderError(out["error"])
        return out["result"]

    # Reading the game.

    def state(self) -> dict:
        """Returns this player's view of the game.

        Returns:
            A dict with at least tick, month, ticks_left, gold, popularity, population, housing, tax, rations,
            stock, buildings and units; tasks add more keys (enemy, allies, lord_alive, game_over, ...) as their
            reference describes.
        """
        return self._call("state")

    def map(self, x0: int = 0, y0: int = 0, x1: int = 399, y1: int = 399) -> str:
        """Returns the tile map as text, one character per tile.

        Args:
            x0: First column. Rows of the result start at x0.
            y0: First row.
            x1: Last column (inclusive).
            y1: Last row (inclusive).

        Returns:
            Newline-separated rows; `rows[y - y0][x - x0]` is tile (x, y). The legend is in the task reference.
        """
        return self._call("ascii_map", x0=x0, y0=y0, x1=x1, y1=y1)

    def find_sites(self, building: str, limit: int = 5, near: Point | None = None) -> list:
        """Finds spots where the game accepts a building now.

        Args:
            building: Building type, e.g. "wheat_farm".
            limit: Maximum number of sites.
            near: Tile (x, y) to sort by distance from; None leaves the order to the bridge.

        Returns:
            Top-left tiles `[{x, y}]`, nearest first, none overlapping each other or a build already queued.
        """
        near = near or (None, None)
        return self._call("find_sites", building=building, limit=limit, near_x=near[0], near_y=near[1])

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

    def events(self, since: int = 0) -> Any:
        """Returns events from the game log.

        Args:
            since: First event sequence number to return. Sequence numbers count log entries, not ticks;
                `advance()` and `end_turn()` return the next one as next_since.

        Returns:
            The events whose seq >= since (month_end, lord_died, match_end, ...).
        """
        return self._call("events", since=since)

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
            The bridge's result for the build.

        Raises:
            CrusaderError: The game would not place it there, or it costs more than you have.
        """
        return self._call("build", building=building, x=x, y=y)

    def build_wall(self, x1: int, y1: int, x2: int, y2: int, kind: str = "wall") -> Any:
        """Builds a straight line of wall from one tile to another.

        Args:
            x1: Column of the first tile.
            y1: Row of the first tile.
            x2: Column of the last tile.
            y2: Row of the last tile.
            kind: "wall", "low_wall", "stairs" or another kind the task reference lists.

        Returns:
            The bridge's result, including the stone charged.
        """
        return self._call("build_wall", x1=x1, y1=y1, x2=x2, y2=y2, kind=kind)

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
            waypoints: Further [x, y] markers walked in order after (x, y) (tasks that offer them).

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
            target_id: Enemy unit id from `state()["units"]`.

        Returns:
            The bridge's result.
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
        """Orders soldiers to attack an enemy wall tile.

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
            The bridge's result.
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

    def pour_oil(self, engineer_ids: UnitIds, x: int, y: int) -> Any:
        """Pours boiling oil at a tile. Not available yet: the bridge always refuses it.

        Args:
            engineer_ids: Your engineers' ids, or None for the on-screen selection.
            x: Target column.
            y: Target row.

        Returns:
            The bridge's result.

        Raises:
            CrusaderError: Always, for now.
        """
        return self._call("pour_oil", engineer_ids=None if engineer_ids is None else list(engineer_ids), x=x, y=y)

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

    def advance(self, ticks: int) -> dict:
        """Runs a single-player game forward; referee matches must use `end_turn()`.

        Args:
            ticks: 1..3000 game ticks.

        Returns:
            The bridge's result, including the events of those ticks and next_since for `events()`.

        Raises:
            CrusaderError: In a referee match, or when the task's tick budget is spent.
        """
        return self._call("advance", ticks=ticks)

    def end_turn(self, max_ticks: int = 200) -> dict:
        """Submits this player's turn in a referee match and waits for the next one.

        Args:
            max_ticks: Most game ticks to wait before the next turn.

        Returns:
            The bridge's result for the turn (what was accepted, refused and happened).
        """
        return self._call("end_turn", max_ticks=max_ticks)
