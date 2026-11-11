"""LLM seat for league matches: an OpenAI-compatible tool loop behind the scripted bots' interface.

Policy name `llm:<model id>` (for example llm:anthropic/claude-haiku-5.5). Environment:
  OPENROUTER_API_KEY   bearer key (never logged)
  MVM_LLM_BUDGET_USD   hard spend limit across the whole process and earlier runs sharing MVM_LLM_USAGE (required)
  MVM_LLM_USAGE        JSONL usage ledger, one line per request (required)
  MVM_MODEL_API_URL    Chat Completions URL (default OpenRouter)
The provider must return `usage.cost`; a response without it stops the match rather than spend unmetered.
"""
import json
import os
import threading
import urllib.error
import urllib.request

import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sdk"))
from crusader import CrusaderError
from mvm_bots import RushBot

URL = os.environ.get("MVM_MODEL_API_URL", "https://openrouter.ai/api/v1/chat/completions")
MAX_REQUESTS = 6      # model requests per seat per slice
ORDER_CAP = 12        # the referee's cap per 200-tick slice
_lock = threading.Lock()
_spent = None

SYSTEM = """You command one side of a 1v1 Stronghold Crusader skirmish through tools. You win when the enemy lord dies; \
if neither lord dies by the tick cap, the higher score wins (the score counts gold earned, buildings and enemy soldiers \
killed). If state has peace_ticks_left above 0, attacks are refused and soldiers may only move inside your own half \
until it reaches 0: build your economy and army then. Without it, the enemy may attack at once.
Each turn the game is paused: read the state, queue at most 12 orders, then call end_turn. The game then runs about \
200 ticks. Orders resolve after end_turn; last turn's results are shown to you next turn. You have at most 6 messages \
per turn, so call several tools in one message and finish with end_turn(note). The note is your only memory between \
turns: write your plan and anything you must remember.
Facts: you start with 2000 to 2500 gold (see gold in the state). Buildings must be placed in your own half; use find_sites to get legal tiles. \
Soldiers need an idle peasant each. A mercenary_post recruits for gold only: arabian_swordsman 80, arabian_archer 75, \
horse_archer 80, assassin 60, slinger 12, slave 5, fire_thrower 100. A barracks recruits archer, spearman, maceman, \
crossbowman, pikeman, swordsman, knight but they also need weapons in an armory. Economy buildings: woodcutter, \
stockpile, hovel (housing), granary, apple_orchard, wheat_farm, dairy_farm, hunters_post, quarry, iron_mine, market, \
mill, bakery, chapel, inn. Tax level is -3 (bribe) to 8; rations are none, half, normal, extra, double. \
Enemy units are only listed near your camera; elsewhere you get coarse minimap dots. look(x, y) moves the camera and \
returns what is visible there.
What past matches showed: a lord has a lot of health and dies only to a large group (about 30 swordsmen) attacking him \
together; small groups sent one after another are killed for nothing. attack_enemy_lord finds the lord and sends the \
units you name at him; repeat it every turn while you assault, because units drift to other fights. Gold is nearly \
fixed: taxing a handful of peasants earns almost nothing, so your starting gold is your army budget and every recruit \
also needs an idle peasant (hovels raise population). Archers near your keep shoot attackers down. Without a granary your \
popularity falls all match and your peasants leave: if my_buildings has no granary, build one first, then an \
apple_orchard. If you are told \
your lord is damaged, pull soldiers back to defend him. Unit id arrays may be [] to mean all your soldiers."""

TOOLS = {
    "find_sites": ("Legal tiles for a building in your half", {"building": "string"}),
    "build": ("Queue a building at a tile from find_sites", {"building": "string", "x": "integer", "y": "integer"}),
    "recruit": ("Queue recruiting soldiers", {"unit": "string", "count": "integer"}),
    "look": ("Move your camera; returns enemy units and buildings visible there", {"x": "integer", "y": "integer"}),
    "attack_enemy_lord": ("Scout the enemy lord and queue your units to attack him", {"unit_ids": "array"}),
    "attack": ("Queue your units to attack an enemy unit id", {"unit_ids": "array", "target_id": "integer"}),
    "attack_building": ("Queue your units to attack an enemy building id", {"unit_ids": "array", "building_id": "integer"}),
    "move": ("Queue your units to walk to a tile", {"unit_ids": "array", "x": "integer", "y": "integer"}),
    "set_tax": ("Queue a tax level, -3..8", {"level": "integer"}),
    "set_rations": ("Queue a ration level", {"level": "string"}),
    "end_turn": ("Finish your turn", {"note": "string"}),
}


def schemas():
    out = []
    for name, (text, fields) in TOOLS.items():
        props = {k: ({"type": "array", "items": {"type": "integer"}} if t == "array" else {"type": t}) for k, t in fields.items()}
        out.append({"type": "function", "function": {"name": name, "description": text, "parameters": {
            "type": "object", "properties": props, "required": list(fields), "additionalProperties": False}}})
    return out


class BudgetExceeded(RuntimeError):
    pass


def spent():
    global _spent
    if _spent is None:
        path = os.environ["MVM_LLM_USAGE"]
        _spent = sum(json.loads(line)["cost"] for line in open(path)) if os.path.exists(path) else 0.0
    return _spent


def charge(record):
    """Refuse before the request when the budget is used up; add the cost after it."""
    global _spent
    with _lock:
        total = spent()
        if "cost" not in record:
            if total >= float(os.environ["MVM_LLM_BUDGET_USD"]):
                raise BudgetExceeded(f"LLM budget used up: ${total:.2f}")
            return total
        _spent = total + record["cost"]
        with open(os.environ["MVM_LLM_USAGE"], "a") as out:
            out.write(json.dumps(dict(record, total=round(_spent, 6))) + "\n")
        return _spent


def enemy_view(state, me):
    units = [u for u in state.get("units", []) if u.get("owner") not in (None, 0, me)]
    return {"enemy_units": [{k: u.get(k) for k in ("id", "type", "x", "y", "health")} for u in units[:25]],
            "enemy_units_total": len(units),
            "enemy_buildings": [{k: b.get(k) for k in ("id", "type", "x", "y")}
                                for b in state.get("enemy", {}).get("buildings", [])[:15]],
            "minimap_enemy_dots": [d[:2] for d in state.get("minimap", []) if d[2] not in (0, me)][:12]}


def summary(state, me):
    """A compact view of redact_state's output: counts instead of long lists, ids kept for own soldiers."""
    out = {k: state[k] for k in ("tick", "month", "ticks_left", "gold", "popularity", "population", "housing", "tax",
                                 "rations", "idle_peasants", "lord_alive", "peace_ticks_left") if k in state}
    out["stock"] = {g: n for g, n in state.get("stock", {}).items() if n}
    mine = {}
    for u in state.get("units", []):
        if u.get("type") == "lord" and u.get("owner") not in (None, 0, me):
            out["enemy_lord_in_view"] = {k: u.get(k) for k in ("id", "x", "y", "health")}
        if u.get("owner") == me:
            group = mine.setdefault(u.get("type"), {"count": 0, "ids": []})
            group["count"] += 1
            if u.get("type") == "lord":
                group["at"] = [u.get("x"), u.get("y")]
            elif len(group["ids"]) < 60:
                group["ids"].append(u.get("id"))
    out["my_units"] = mine
    buildings = {}
    for b in state.get("buildings", []):
        buildings[b.get("type")] = buildings.get(b.get("type"), 0) + 1
    out["my_buildings"] = buildings
    out["camera"] = state.get("view", {}).get("centre")
    out.update(enemy_view(state, me))
    return out


class LLMBot(RushBot):
    def __init__(self, player, model):
        super().__init__(player)
        self.model = model
        self.note = ""
        self.last = []          # last turn's orders with their results
        self.names = []         # this turn's accepted orders, as text
        self.requests = 0
        self.since = 10 ** 6    # game ticks since the model last acted

    def resolved(self, result):
        names = list(self.names)
        super().resolved(result)
        self.last = [f"{n}: {'ok' if r.get('ok') is True else 'refused: ' + str(r.get('error'))}"
                     for n, r in zip(names, result.get("results", []))]
        alert = result.get("alert")
        if alert:
            self.last.append(f"alert: {json.dumps(alert)[:300]}")
        self.names.clear()
        self.since += result.get("ticks_run", 200)
        self.urgent = any("lord" in line for line in self.last)

    def ask(self, messages):
        charge({})
        payload = {"model": self.model, "messages": messages, "tools": schemas(), "tool_choice": "auto",  # forced tool use is refused by some models (Sonnet 5.5)
                   "max_tokens": 900, "usage": {"include": True}}
        request = urllib.request.Request(URL, data=json.dumps(payload).encode(), headers={
            "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"], "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=90) as response:
            body = json.load(response)
        usage = body.get("usage") or {}
        if "cost" not in usage:
            raise RuntimeError("provider response has no usage.cost; refusing to spend unmetered")
        charge({"model": self.model, "player": self.player, "turn": self.turn, "cost": usage["cost"],
                "in": usage.get("prompt_tokens"), "out": usage.get("completion_tokens")})
        self.requests += 1
        return body["choices"][0]["message"]

    def call(self, game, name, args):
        if name not in TOOLS or set(args) != set(TOOLS[name][1]):
            return {"error": "unknown tool or wrong arguments"}
        if name == "find_sites":
            return game.find_sites(args["building"], limit=3)
        if name == "look":
            game.look(args["x"], args["y"])
            return enemy_view(game.state(), self.player)
        if "unit_ids" in args and not args["unit_ids"]:
            args = dict(args, unit_ids=[u["id"] for u in game.state().get("units", [])
                                        if u.get("owner") == self.player and u.get("type") not in ("lord", "peasant")])
            if not args["unit_ids"]:
                return {"error": "you have no soldiers"}
        if name == "attack_enemy_lord":
            lord = self.find_lord(game)
            if not lord:
                return {"error": "enemy lord not found at any minimap dot this turn; try look() near the enemy keep"}
            name, args = "attack", {"unit_ids": args["unit_ids"], "target_id": lord["id"]}
        if len(self.pending) >= ORDER_CAP:
            return {"error": "order cap reached this turn"}
        before = self.accepted
        self.order(game, name, *(args[k] for k in TOOLS[name][1]))
        if self.accepted == before:
            return {"error": "refused at submission"}
        self.names.append(f"{name} {json.dumps(args)[:120]}")
        return {"queued": True}

    def find_lord(self, game):
        """Look at each enemy minimap dot (reads are free) until the enemy lord is in view, as RushBot does."""
        state = game.state()
        for dot in [None] + [d for d in state.get("minimap", []) if d[2] not in (0, self.player)][:10]:
            if dot:
                game.look(dot[0], dot[1])
                state = game.state()
            lord = next((u for u in state.get("units", [])
                         if u.get("owner") not in (None, 0, self.player) and u.get("type") == "lord"), None)
            if lord:
                return lord
        return None

    def step(self, game):
        if self.since < 150 and not getattr(self, "urgent", False):
            self.turn += 1  # alerts cut slices to 25 ticks; units keep their orders, so skip the model until 150 pass
            return
        self.since = 0
        turn, messages = None, []
        try:
            turn = {"you_are_player": self.player, "turn": self.turn, "note_from_last_turn": self.note,
                    "last_turn_results": self.last, "state": summary(game.state(), self.player)}
            messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": json.dumps(turn)}]
            for _ in range(MAX_REQUESTS):
                try:
                    message = self.ask(messages)
                except BudgetExceeded:
                    raise
                except urllib.error.HTTPError as exc:
                    if exc.code < 500 and exc.code != 429:  # a request the provider rejects would void every turn
                        raise RuntimeError(f"model request rejected: HTTP {exc.code} {exc.read()[:300]!r}")
                    print(f"player {self.player} model request failed: HTTP {exc.code}")
                    return
                except OSError as exc:  # a network error ends this turn with the orders queued so far
                    print(f"player {self.player} model request failed: {type(exc).__name__}")
                    return
                messages.append(message)
                if not message.get("tool_calls"):
                    messages.append({"role": "user", "content": "Call tools to act, then end_turn(note)."})
                for item in message.get("tool_calls") or []:
                    name = item["function"]["name"]
                    try:
                        args = json.loads(item["function"]["arguments"] or "{}")
                        if name == "end_turn":
                            self.note = str(args.get("note", ""))[:600]
                            return
                        result = self.call(game, name, args)
                    except (CrusaderError, ValueError, TypeError, KeyError) as exc:
                        result = {"error": str(exc)[:200]}
                    messages.append({"role": "tool", "tool_call_id": item["id"], "content": json.dumps(result)})
        finally:
            if os.environ.get("MVM_LLM_TRACE") and turn:  # what the model saw, said and did: needed to explain a match
                with open(os.environ["MVM_LLM_TRACE"], "a") as out:
                    out.write(json.dumps({"match_id": getattr(self, "match_id", None), "model": self.model, "player": self.player, "turn": self.turn, "saw": turn,
                                          "exchange": messages[2:], "note": self.note}) + "\n")
            self.turn += 1


def demo():
    class Fake:
        def state(self): return {"gold": 2000, "units": [{"id": 5, "type": "lord", "owner": 1, "x": 9, "y": 9},
                                                         {"id": 7, "type": "lord", "owner": 2, "x": 1, "y": 1}],
                                 "minimap": [[0, 0, 2]], "buildings": [{"type": "keep"}], "stock": {"wood": 0, "apples": 3}}
        def find_sites(self, building, limit=5): return [{"x": 1, "y": 2}]
        def look(self, x, y): return {}
        def build(self, *a): return {"queued": 1}
        def attack(self, ids, target): self.hit = (list(ids), target); return {"queued": 1}
    bot = LLMBot(1, "test")
    replies = iter([{"tool_calls": [{"id": "a", "function": {"name": "find_sites", "arguments": '{"building": "hovel"}'}},
                                    {"id": "b", "function": {"name": "build", "arguments": '{"building": "hovel", "x": 1, "y": 2}'}},
                                    {"id": "c", "function": {"name": "nuke", "arguments": "{}"}}]},
                    {"tool_calls": [{"id": "d", "function": {"name": "end_turn", "arguments": '{"note": "rush"}'}}]}])
    bot.ask = lambda messages: next(replies)
    bot.step(Fake())
    assert bot.pending == ["build"] and bot.note == "rush" and bot.turn == 1
    bot.resolved({"results": [{"ok": True}], "ticks_run": 200})
    assert bot.last == ['build {"building": "hovel", "x": 1, "y": 2}: ok']
    fake = Fake()
    fake.state = lambda: {"units": [{"id": 3, "type": "arabian_swordsman", "owner": 1}, {"id": 5, "type": "lord", "owner": 1},
                                    {"id": 7, "type": "lord", "owner": 2}]}
    assert bot.call(fake, "attack_enemy_lord", {"unit_ids": []}) == {"queued": True} and fake.hit == ([3], 7)
    bot.since = 0  # as if the model had just acted
    bot.resolved({"results": [{"ok": True}], "ticks_run": 25})
    bot.ask = None  # 25 ticks after acting: the model must not be called
    bot.step(fake)
    assert bot.turn == 2 and bot.since == 25
    s = summary(Fake().state(), 1)
    assert s["stock"] == {"apples": 3} and s["enemy_units"][0]["id"] == 7 and s["my_units"]["lord"]["at"] == [9, 9]
    import tempfile
    global _spent
    with tempfile.TemporaryDirectory() as d:
        os.environ.update(MVM_LLM_USAGE=d + "/u.jsonl", MVM_LLM_BUDGET_USD="0.5")
        _spent = None
        charge({})
        charge({"cost": 0.6})
        try:
            charge({})
            raise AssertionError("budget not enforced")
        except BudgetExceeded:
            pass
        _spent = None
        assert abs(spent() - 0.6) < 1e-9  # the ledger carries the total across processes
    print("MVM-LLM-BOT PASS")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sdk"))
    demo()
