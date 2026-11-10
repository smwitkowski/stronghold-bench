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
