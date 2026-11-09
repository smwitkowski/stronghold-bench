"""crusader-sdk: play Stronghold Crusader through bench-bridge. See /bench/docs."""
import json
import os
import urllib.error
import urllib.request

__all__ = ["Game", "CrusaderError"]


class CrusaderError(Exception):
    """The game rejected a command; the message says why."""


class Game:
    def __init__(self, url, token=None):
        self.url = url.rstrip("/")
        self.token = token

    @classmethod
    def connect(cls, url=None, token=None):
        return cls(url or os.environ.get("CRUSADER_URL", "http://game:8000"),
                   token if token is not None else os.environ.get("CRUSADER_TOKEN"))

    def _call(self, cmd, **args):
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

    def state(self):
        return self._call("state")

    def map(self, x0=0, y0=0, x1=399, y1=399):
        """The tile map as text; only tiles x0..x1, y0..y1 if given (rows still start at x0)."""
        return self._call("ascii_map", x0=x0, y0=y0, x1=x1, y1=y1)

    def find_sites(self, building, limit=5, near=None):
        near = near or (None, None)
        return self._call("find_sites", building=building, limit=limit, near_x=near[0], near_y=near[1])

    def look(self, x, y):
        """Parity tasks: centre the camera on tile (x, y); returns the view (centre, [y, x0, x1] per row)."""
        return self._call("look", x=x, y=y)

    def select(self, unit_ids):
        """Parity tasks: select these of your soldiers on screen; move/attack with unit_ids None then order them."""
        return self._call("select", unit_ids=list(unit_ids))

    def events(self, since=0):
        """Events whose seq >= since (seq numbers the log, not ticks); advance() returns next_since."""
        return self._call("events", since=since)

    def build(self, building, x, y):
        return self._call("build", building=building, x=x, y=y)

    def demolish(self, building_id):
        return self._call("demolish", building_id=building_id)

    def set_tax(self, level):
        return self._call("set_tax", level=level)

    def set_rations(self, level):
        return self._call("set_rations", level=level)

    def trade(self, good, qty):
        return self._call("trade", good=good, qty=qty)

    def recruit(self, unit, count=1):
        return self._call("recruit", unit=unit, count=count)

    def move(self, unit_ids, x, y, waypoints=None):
        """waypoints (tasks that offer them): further [x, y] markers walked in order after (x, y)."""
        ids = None if unit_ids is None else list(unit_ids)
        if waypoints is None:
            return self._call("move", unit_ids=ids, x=x, y=y)
        return self._call("move", unit_ids=ids, x=x, y=y, waypoints=[list(p) for p in waypoints])

    # Tasks that offer them (their docs say so): the unit panel's buttons and orders.
    def set_stance(self, unit_ids, stance):
        """stance: "stand_ground", "defensive" or "aggressive"."""
        return self._call("set_stance", unit_ids=None if unit_ids is None else list(unit_ids), stance=stance)

    def stop(self, unit_ids):
        return self._call("stop", unit_ids=None if unit_ids is None else list(unit_ids))

    def disband(self, unit_ids):
        return self._call("disband", unit_ids=None if unit_ids is None else list(unit_ids))

    def patrol(self, unit_ids, points):
        return self._call("patrol", unit_ids=None if unit_ids is None else list(unit_ids), points=[list(p) for p in points])

    def attack_ground(self, unit_ids, x, y):
        return self._call("attack_ground", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def attack_wall(self, unit_ids, x, y):
        return self._call("attack_wall", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def attack(self, unit_ids, target_id):
        return self._call("attack", unit_ids=None if unit_ids is None else list(unit_ids), target_id=target_id)

    def attack_building(self, unit_ids, building_id):
        return self._call("attack_building", unit_ids=None if unit_ids is None else list(unit_ids), building_id=building_id)

    # Tasks that offer them (their docs say so): siege engines.
    def build_siege(self, engineer_ids, engine, x, y):
        """engine: "catapult", "trebuchet", "battering_ram", "siege_tower", "portable_shield" or "fire_ballista"; (x, y) is
        the tent's top-left tile."""
        return self._call("build_siege", engineer_ids=None if engineer_ids is None else list(engineer_ids), engine=engine, x=x, y=y)

    def man(self, engineer_ids, engine_id):
        return self._call("man", engineer_ids=None if engineer_ids is None else list(engineer_ids), engine_id=engine_id)

    def unman(self, engine_id):
        return self._call("unman", engine_id=engine_id)

    def buy_ammo(self, engine_id):
        return self._call("buy_ammo", engine_id=engine_id)

    def throw_cow(self, engine_id, x, y):
        return self._call("throw_cow", engine_id=engine_id, x=x, y=y)

    def set_ladder(self, unit_ids, x, y):
        return self._call("set_ladder", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def dig_tunnel(self, unit_ids, x, y):
        return self._call("dig_tunnel", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def repair(self, building_id):
        return self._call("repair", building_id=building_id)

    def set_building_active(self, building_id, active):
        return self._call("set_building_active", building_id=building_id, active=active)

    def set_workshop_product(self, building_id, weapon):
        return self._call("set_workshop_product", building_id=building_id, weapon=weapon)

    def set_food_allowed(self, food, allowed):
        return self._call("set_food_allowed", food=food, allowed=allowed)

    def set_gate(self, building_id, open):
        return self._call("set_gate", building_id=building_id, open=open)

    def plan_moat(self, x1, y1, x2, y2, dig=True):
        return self._call("plan_moat", x1=x1, y1=y1, x2=x2, y2=y2, dig=dig)

    def dig_moat(self, unit_ids, x, y):
        return self._call("dig_moat", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def fill_moat(self, unit_ids, x, y):
        return self._call("fill_moat", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def delete_wall(self, x, y):
        return self._call("delete_wall", x=x, y=y)

    def light_pitch(self, unit_ids, x, y):
        return self._call("light_pitch", unit_ids=None if unit_ids is None else list(unit_ids), x=x, y=y)

    def oil_duty(self, engineer_ids, smelter_id):
        return self._call("oil_duty", engineer_ids=None if engineer_ids is None else list(engineer_ids), smelter_id=smelter_id)

    def pour_oil(self, engineer_ids, x, y):
        return self._call("pour_oil", engineer_ids=None if engineer_ids is None else list(engineer_ids), x=x, y=y)

    def report(self, page):
        return self._call("report", page=page)

    def building_info(self, building_id):
        return self._call("building_info", building_id=building_id)

    def ally_order(self, ally, order, target=None):
        return self._call("ally_order", ally=ally, order=order, target=target)

    def ally_send_goods(self, ally, good, qty):
        return self._call("ally_send_goods", ally=ally, good=good, qty=qty)

    def ally_request_goods(self, ally, good, qty):
        return self._call("ally_request_goods", ally=ally, good=good, qty=qty)

    def ally_answer(self, ally, accept):
        return self._call("ally_answer", ally=ally, accept=accept)

    def build_wall(self, x1, y1, x2, y2, kind="wall"):
        return self._call("build_wall", x1=x1, y1=y1, x2=x2, y2=y2, kind=kind)

    def advance(self, ticks):
        """Advance a single-player game; referee matches must use end_turn()."""
        return self._call("advance", ticks=ticks)

    def end_turn(self, max_ticks=200):
        """Submit this player's turn and wait for up to max_ticks of game time."""
        return self._call("end_turn", max_ticks=max_ticks)
