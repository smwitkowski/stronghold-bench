"""Two SDK-only strategies for a referee match (no direct game-memory access)."""
from crusader import CrusaderError


class RushBot:
    def __init__(self, player=1):
        self.turn = 0
        self.player = player

    def step(self, game):
        state = game.state()
        buildings = state.get("buildings", [])
        if not any(b.get("type") == "mercenary_post" for b in buildings):
            sites = game.find_sites("mercenary_post", limit=1)
            if sites:
                site = sites[0]
                if isinstance(site, dict):
                    game.build("mercenary_post", site["x"], site["y"])
                else:
                    game.build("mercenary_post", *site[:2])
        else:
            game.recruit("arabian_swordsman", count=min(5, max(1, state.get("idle_peasants", 1))))
        self.attack(game, state)
        self.turn += 1

    def attack(self, game, state):
        units = [u["id"] for u in state.get("units", [])
                 if u.get("owner") == self.player and u.get("type") == "arabian_swordsman"]
        # Enemy lords are shown among visible units, not in enemy.lords.
        enemies = [u for u in state.get("units", []) if u.get("owner") not in (None, 0, self.player)]
        target = next((u for u in enemies if u.get("type") == "lord"), None)
        if units and target:
            game.attack(units, target["id"])
        elif units and state.get("minimap"):
            x, y, _ = state["minimap"][0]
            game.move(units, x, y)


class EconomyBot(RushBot):
    """Spend the opening turns on an economy before recruiting and attacking."""
    def step(self, game):
        if self.turn < 3:
            game.state()
            if self.turn == 0:
                game.set_tax(1)
            elif self.turn == 1:
                game.set_rations("normal")
            else:
                sites = game.find_sites("woodcutter", limit=1)
                if sites:
                    site = sites[0]
                    game.build("woodcutter", site["x"], site["y"]) if isinstance(site, dict) else game.build("woodcutter", *site[:2])
            self.turn += 1
        else:
            super().step(game)
