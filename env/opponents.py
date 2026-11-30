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



class HybridBot(EconomyBot):
    pass

def make_opponent(spec, player=2, **kwargs):
    if spec == "cpu": return None
    if spec.startswith("llm:"): return LLMOpponent(spec[4:], player=player, **kwargs)
    try: return {"nop": NopBot, "rush": RushBot, "castle": CastleBot, "hybrid": HybridBot}[spec](player=player)
    except KeyError: raise ValueError(f"unknown opponent: {spec}") from None

class LLMOpponent:
    def __init__(self, model, player=2, client=None, max_messages=12, meter=None,
                 max_input_tokens=32768, max_output_tokens=1024, max_consecutive_malformed=3):
        if not model or max_messages < 2:
            raise ValueError("model and at least two context messages are required")
        if max_input_tokens <= 0 or max_output_tokens <= 0:
            raise ValueError("token limits must be positive")
        if max_consecutive_malformed < 1:
            raise ValueError("max_consecutive_malformed must be positive")
        if client is None:
            from openai import OpenAI
            client = OpenAI(max_retries=0)
        self.model, self.player, self.client, self.max_messages = model, player, client, max_messages
        self.meter = meter
        self.max_input_tokens, self.max_output_tokens = max_input_tokens, max_output_tokens
        self.max_consecutive_malformed = max_consecutive_malformed
        self.consecutive_malformed = 0
        self.parse_refusals = 0
        self.messages = []

    def step(self, game):
        import json
        from bridge.commands import openai_tools
        self.messages.append({"role": "user", "content": json.dumps(game.state())})
        if len(self.messages) > self.max_messages:
            cutoff = len(self.messages) - self.max_messages
            cutoff = next((i for i in range(cutoff, len(self.messages))
                           if self.messages[i]["role"] == "user"), len(self.messages) - 1)
            self.messages = self.messages[cutoff:]
        tools = openai_tools()
        # Count UTF-8 bytes plus a generous framing allowance. This requires a
        # provider whose tokenization and tool framing fit within this bound.
        payload = json.dumps({"messages": self.messages, "tools": tools}, ensure_ascii=False).encode("utf-8")
        input_bound = len(payload) + 4096 + 32 * (len(self.messages) + len(tools))
        if input_bound > self.max_input_tokens:
            raise ValueError("LLM request exceeds input token bound")
        if self.meter is not None:
            self.meter.reserve(self.model, self.max_input_tokens, self.max_output_tokens)
        response = self.client.chat.completions.create(
            model=self.model, messages=self.messages, tools=tools,
            max_completion_tokens=self.max_output_tokens)
        message = response.choices[0].message
        calls = message.tool_calls or []
        assistant_msg = {"role": "assistant", "content": getattr(message, "content", None)}
        if calls:
            assistant_msg["tool_calls"] = [
                call.model_dump() if hasattr(call, "model_dump") else {
                    "id": getattr(call, "id", f"call_{i}"),
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": call.function.arguments},
                }
                for i, call in enumerate(calls)
            ]
        self.messages.append(assistant_msg)
        any_valid = False
        for i, call in enumerate(calls):
            call_id = getattr(call, "id", f"call_{i}")
            name = call.function.name
            try:
                args = json.loads(call.function.arguments)
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
            except (ValueError, TypeError):
                self.parse_refusals += 1
                result = {"error": "invalid JSON arguments; expected a JSON object", "stage": "parse"}
            else:
                any_valid = True
                try:
                    if name == "end_turn":
                        result = {"ok": True, "message": "Turn ends after tool calls."}
                    else:
                        result = game._call(name, **args)
                except CrusaderError as exc:
                    result = {"error": str(exc), "status": exc.status}
            self.messages.append({"role": "tool", "tool_call_id": call_id,
                                  "content": json.dumps(result, default=str)})
        if calls and not any_valid:
            self.consecutive_malformed += 1
            if self.consecutive_malformed >= self.max_consecutive_malformed:
                raise ValueError(f"forfeit: {self.consecutive_malformed} consecutive malformed tool turns")
        else:
            self.consecutive_malformed = 0

    def resolved(self, result): pass
