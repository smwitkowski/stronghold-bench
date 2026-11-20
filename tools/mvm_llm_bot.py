"""LLM seat for league matches: an OpenAI-compatible tool loop behind the scripted bots' interface.

Policy name `llm:<model id>` (for example llm:anthropic/claude-haiku-5.5). Environment:
  OPENROUTER_API_KEY   bearer key (never logged)
  MVM_LLM_BUDGET_USD   hard spend limit across the whole process and earlier runs sharing MVM_LLM_USAGE (required)
  MVM_LLM_USAGE        JSONL usage ledger, one line per request (required)
  MVM_MODEL_API_URL    Chat Completions URL (default OpenRouter)
The provider must return `usage.cost`; a response without it stops the match rather than spend unmetered.
"""
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request

import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sdk"))
from crusader import CrusaderError
from mvm_bots import RushBot

URL = os.environ.get("MVM_MODEL_API_URL", "https://openrouter.ai/api/v1/chat/completions")
MAX_REQUESTS = 8      # more requests for the full command surface
HTTP_TIMEOUT = float(os.environ.get("MVM_LLM_HTTP_TIMEOUT", "90"))  # seconds per model request
RETRIES = int(os.environ.get("MVM_LLM_RETRIES", "3"))  # transient failures retried before the turn is given up
RETRY_WAIT = 10       # seconds, times the attempt number; the game stays paused while the seat waits
ORDER_CAP = 12        # the referee's cap per 200-tick slice
TOOL_MESSAGE_CAP = 6000  # maximum characters in each serialized tool result
STATE_EVENTS_CAP = 40000  # maximum serialized state or events result characters
_lock = threading.Lock()
_spent = None

REFERENCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "mvm-llm-reference.md")
with open(REFERENCE, "rb") as reference:
    _reference_bytes = reference.read()
REFERENCE_TEMPLATE = _reference_bytes.decode("utf-8")


def scenario_reference(scenario):
    """Render the reference using the named local scenario's cap rule."""
    import re
    if not isinstance(scenario, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", scenario):
        raise ValueError("invalid scenario identifier")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bridge", "scenarios", scenario + ".json")
    with open(path, encoding="utf-8") as source:
        config = json.load(source)
    mvm = config.get("mvm")
    if not isinstance(mvm, dict) or not isinstance(mvm.get("draw_at_cap", False), bool):
        raise ValueError("scenario does not define a valid MVM cap rule")
    if mvm.get("cap_rule") == "lord_health":
        cap = ("At the tick cap, the side whose lord has more health left, as a share of its starting health, wins "
               "if the difference is more than 5 percentage points of full health; otherwise the match is a draw.")
    elif mvm.get("draw_at_cap", False):
        cap = "At the tick cap, the match is a draw."
    else:
        cap = ("At the tick cap, skirmish scores excluding market sales decide the winner; scores within 5% are a draw. "
               "The score is ((gold earned − market sales) / 10 + 100 × building points + kill points) × "
               "(1 + lord kills / 4) × 200 / (200 + months); it is zero if the starting lord dies.")
    if "start_gold" in mvm:
        ticks = config["tick_budget"]
        cap += f" The tick cap is {ticks} ticks ({ticks / 800:g} months); starting gold is {mvm['start_gold']}."
    objective = (mvm["probe_goal"] if isinstance(mvm.get("probe_goal"), str) and mvm["probe_goal"] else
                 "The surviving lord wins when the opposing lord dies. " + cap)
    if mvm.get("task_line"):
        objective += " " + mvm["task_line"]
    rendered = REFERENCE_TEMPLATE.replace(
        "{{SCENARIO_CAP_RULE}} The bot replaces this marker with the scenario cap rule: a draw when `draw_at_cap` is true, or the skirmish score rule otherwise.", objective)
    if "start_gold" in mvm:
        rendered = rendered.replace("The scenario sets 2,000 starting gold per side.",
                                    f"The scenario sets {mvm['start_gold']:,} starting gold per side.")
    if mvm.get("view_version", 1) == 2:
        rendered += ("\n## ASCII map legend\n\n"
                     "` ` off map; `#` wall (including walls on building tiles); `~` water or off-limits ground; "
                     "`^` blocked ground; `f` farmland or wheat farm; `,` farmable grass; `.` other land; "
                     "`B` anonymous or unlisted building. Own building glyphs: `h` hovel, `w` woodcutter, "
                     "`m` market, `c` chapel or church, `a` apple orchard, `d` dairy farm, `p` hunters post, "
                     "`n` mill, `k` bakery, `g` granary, `s` stockpile, `q` quarry, `b` brewery, `i` inn, "
                     "`o` well, `j` hops farm, `K` keep. Walls take precedence over buildings; buildings take "
                     "precedence over terrain.\n\n"
                     "A wall line is refused before queuing if any tile is off-map or blocked, so nothing is placed; "
                     "crenellations may include existing wall tiles. The game can still place only part of a queued line.\n")
    if mvm.get("cap_rule") == "lord_health":
        rendered += ("\nAttack and attack_building orders are checked against your camera view captured at the start "
                     "of turn resolution, after your look calls and before either side's orders are dispatched. "
                     "The named target must be a visible enemy unit or building; other targets are refused.\n")
    return rendered


def bridge_scenario(game):
    with urllib.request.urlopen(game.url + "/health", timeout=10) as response:
        health = json.load(response)
    if health.get("ok") is not True:
        raise RuntimeError("bridge health check failed")
    return health.get("scenario")
TEMPERATURE = 0  # Explicitly fixed for every model request in a match.
READS = frozenset({"commands", "state", "look", "events", "ascii_map", "select", "find_sites", "building_info", "report"})


def schemas(catalog):
    """Translate the referee catalog to OpenAI function tools, adding seat memory to end_turn."""
    if not isinstance(catalog, list) or not catalog:
        raise RuntimeError("referee returned no command catalog")
    tools = []
    names = set()
    import re
    for item in catalog:
        name = item["name"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name) or name in names:
            raise ValueError(f"invalid or duplicate referee tool name: {name!r}")
        names.add(name)
        parameters = json.loads(json.dumps(item["parameters"]))
        if name == "end_turn":
            # The league runner submits the referee turn after both bots finish stepping.
            parameters = {"type": "object", "properties": {
                "note": {"type": "string", "description": "Memory for your next turn."}},
                "required": ["note"], "additionalProperties": False}
        description = item["description"]
        if name == "attack":
            description += (" An attack order can leave archers and other ranged units standing when the target is "
                            "beyond their shooting range; move them into range first.")
        tools.append({"type": "function", "function": {"name": name, "description": description,
                                                        "parameters": parameters}})
    if "end_turn" not in names:
        raise RuntimeError("referee command catalog lacks end_turn")
    return tools


def tool_content(result, name=None):
    """Serialize results as JSON, with bounded previews for oversized results."""
    content = json.dumps(result)
    cap = STATE_EVENTS_CAP if name in {"state", "events"} else TOOL_MESSAGE_CAP
    if len(content) <= cap:
        return content
    guidance = ("Result truncated; preview is incomplete. For state, use select or look to narrow your view. "
                "For ascii_map, narrow x0, y0, x1, y1 to a smaller area. "
                "For events, increase since to a more recent event sequence number.")
    low, high = 0, len(content)
    while low < high:
        mid = (low + high + 1) // 2
        preview = json.dumps({"truncated": True, "guidance": guidance, "preview": content[:mid]})
        if len(preview) <= cap:
            low = mid
        else:
            high = mid - 1
    return json.dumps({"truncated": True, "guidance": guidance, "preview": content[:low]})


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


def summary(state, me, previous_gold=None, view_version="2"):
    """A compact view of redact_state's output: counts instead of long lists, ids kept for own soldiers."""
    out = {k: state[k] for k in ("tick", "month", "ticks_left", "gold", "popularity", "population", "housing", "tax",
                                 "rations", "idle_peasants", "lord_alive", "peace_ticks_left") if k in state}
    out["stock"] = dict(state.get("stock", {}))
    if view_version == "2":
        # Assumed ration factors: none=0, half=0.5, normal=1, extra=1.5, double=2.
        factors = {"none": 0, "half": 0.5, "normal": 1, "extra": 1.5, "double": 2,
                   0: 0, 1: 0.5, 2: 1, 3: 1.5, 4: 2}
        population = state.get("population")
        factor = factors.get(state.get("rations"))
        ticks_per_month = state.get("ticks_per_month")
        food = sum(out["stock"].get(good, 0) for good in ("apples", "cheese", "meat", "bread"))
        eaten = population * 3 * factor * ticks_per_month / 15000 if population and factor and ticks_per_month else 0
        gold = state.get("gold")
        out["economy"] = {"gold_change_since_last_turn": gold - previous_gold if gold is not None and previous_gold is not None else None,
                          "food_months_left": round(food / eaten, 1) if eaten else None,
                          "population": population, "housing": state.get("housing"),
                          "idle_peasants": state.get("idle_peasants")}
    mine = {}
    for u in state.get("units", []):
        if u.get("type") == "lord" and u.get("owner") not in (None, 0, me):
            out["enemy_lord_in_view"] = {k: u.get(k) for k in ("id", "x", "y", "health")}
        if u.get("owner") == me:
            group = mine.setdefault(u.get("type"), {"count": 0, "ids": []})
            group["count"] += 1
            if u.get("type") == "lord":
                group["at"] = [u.get("x"), u.get("y")]
            if len(group["ids"]) < 60:
                group["ids"].append(u.get("id"))
    out["my_units"] = mine
    buildings, counts = {}, {}
    for b in state.get("buildings", []):
        kind = b.get("type")
        counts[kind] = counts.get(kind, 0) + 1
        group = buildings.setdefault(kind, [])
        if len(group) < 60:
            group.append([b.get("id"), b.get("x"), b.get("y")])
    out["my_buildings"] = buildings
    out["my_building_counts"] = counts
    out["camera"] = state.get("view", {}).get("centre")
    out.update(enemy_view(state, me))
    return out


class LLMBot(RushBot):
    def __init__(self, player, model):
        super().__init__(player)
        self.model = model
        self.view_version = os.environ.get("MVM_LLM_VIEW", "2")
        if self.view_version not in ("1", "2"):
            raise ValueError("MVM_LLM_VIEW must be 1 or 2")
        self.providers = set()
        self.note = ""
        self.last = []
        self.names = []
        self.requests = 0
        self.finish_reasons = []
        self.since = 10 ** 6
        self.tools = None
        self.tool_names = set()
        self.system = None
        self.reference_sha256 = None
        self.reference_version = None
        self.previous_gold = None

    def set_scenario(self, scenario):
        self.system = scenario_reference(scenario)
        self.reference_sha256 = hashlib.sha256(self.system.encode("utf-8")).hexdigest()
        self.reference_version = self.reference_sha256[:12]

    def model_settings(self):
        return {"model": self.model, "temperature": TEMPERATURE, "providers": sorted(self.providers),
                "reference_sha256": self.reference_sha256, "reference_version": self.reference_version,
                "view_version": self.view_version}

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
        payload = {"model": self.model, "messages": messages, "tools": self.tools, "tool_choice": "auto",
                   "max_tokens": 16000, "usage": {"include": True}, "temperature": TEMPERATURE}
        request = urllib.request.Request(URL, data=json.dumps(payload).encode(), headers={
            "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"], "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            body = json.load(response)
        usage = body.get("usage") or {}
        if "cost" not in usage:
            raise RuntimeError("provider response has no usage.cost; refusing to spend unmetered")
        provider = body.get("provider")
        record = {"match_id": getattr(self, "match_id", None), "model": self.model, "player": self.player,
                  "turn": self.turn, "cost": usage["cost"], "temperature": TEMPERATURE, "provider": provider,
                  "reference_sha256": self.reference_sha256, "reference_version": self.reference_version,
                  "in": usage.get("prompt_tokens"), "out": usage.get("completion_tokens"),
                  "max_tokens": payload["max_tokens"], "finish_reason": body["choices"][0].get("finish_reason")}
        if "codex" in body:
            record["codex"] = body["codex"]
        charge(record)
        if provider is not None:
            self.providers.add(provider)
        self.requests += 1
        self.finish_reasons.append(body["choices"][0].get("finish_reason"))
        return body["choices"][0]["message"]

    def ask_retrying(self, messages):
        """Retry 5xx, 429 and network errors: a failed request would otherwise cost the seat its whole turn."""
        for attempt in range(1, RETRIES + 1):
            try:
                return self.ask(messages)
            except urllib.error.HTTPError as exc:
                if exc.code < 500 and exc.code != 429:
                    raise
                why = f"HTTP {exc.code}"
            except OSError as exc:
                why = type(exc).__name__
            print(f"{getattr(self, 'match_id', None)} player {self.player} turn {self.turn} model request failed: "
                  f"{why}; retry {attempt}/{RETRIES}", flush=True)
            time.sleep(RETRY_WAIT * attempt)
        return self.ask(messages)

    def call(self, game, name, args):
        if name not in self.tool_names or name == "end_turn":
            return {"error": "unknown tool"}
        is_order = name not in READS
        try:
            result = game._call(name, **args)
        except CrusaderError as exc:
            if is_order:
                self.refused += 1
            return {"error": str(exc)}
        if is_order:
            self.accepted += 1
            self.pending.append(name)
            self.names.append(f"{name} {json.dumps(args)[:120]}")
        return result

    def step(self, game):
        turn, messages, tool_sizes = None, [], []
        try:
            if self.system is None:
                self.set_scenario(bridge_scenario(game))
            if self.tools is None:
                self.tools = schemas(game._call("commands"))
                self.tool_names = {tool["function"]["name"] for tool in self.tools}
            if self.since < 150 and not getattr(self, "urgent", False):
                return
            self.since = 0
            self.finish_reasons = []
            state = game.state()
            turn = {"you_are_player": self.player, "turn": self.turn, "note_from_last_turn": self.note,
                    "last_turn_results": self.last, "state": summary(state, self.player, self.previous_gold, self.view_version)}
            self.previous_gold = state.get("gold")
            messages = [{"role": "system", "content": self.system}, {"role": "user", "content": json.dumps(turn)}]
            finished = False
            for _ in range(MAX_REQUESTS):
                try:
                    message = self.ask_retrying(messages)
                except BudgetExceeded:
                    raise
                except urllib.error.HTTPError as exc:
                    if exc.code < 500 and exc.code != 429:
                        raise RuntimeError(f"model request rejected: HTTP {exc.code} {exc.read()[:300]!r}")
                    print(f"{getattr(self, 'match_id', None)} player {self.player} turn {self.turn} LOST TURN: HTTP {exc.code}")
                    break
                except OSError as exc:
                    print(f"{getattr(self, 'match_id', None)} player {self.player} turn {self.turn} LOST TURN: {type(exc).__name__}")
                    break
                messages.append(message)
                calls = message.get("tool_calls") or []
                if not calls:
                    messages.append({"role": "user", "content": "Call tools to act, then end_turn with a note."})
                for item in calls:
                    name = item["function"]["name"]
                    try:
                        args = json.loads(item["function"]["arguments"] or "{}")
                        if not isinstance(args, dict):
                            raise ValueError("tool arguments must be an object")
                        if finished:
                            result = {"error": "turn already ended"}
                        elif name == "end_turn":
                            self.note = str(args.pop("note", ""))[:600]
                            finished = True
                            result = {"ending_turn": True}
                        else:
                            result = self.call(game, name, args)
                    except (CrusaderError, ValueError, TypeError, KeyError) as exc:
                        result = {"error": str(exc)}
                    content = tool_content(result, name)
                    tool_sizes.append({"tool_call_id": item["id"], "name": name,
                                       "original_chars": len(json.dumps(result)), "sent_chars": len(content)})
                    messages.append({"role": "tool", "tool_call_id": item["id"], "content": content})
                if finished:
                    break
        finally:
            if os.environ.get("MVM_LLM_TRACE") and turn:
                with open(os.environ["MVM_LLM_TRACE"], "a") as out:
                    out.write(json.dumps({"match_id": getattr(self, "match_id", None), "model": self.model,
                                          "player": self.player, "turn": self.turn, "saw": turn,
                                          "exchange": messages[2:], "tool_sizes": tool_sizes, "finish_reasons": self.finish_reasons, "note": self.note}) + "\n")
            self.turn += 1


def demo():
    def spec(name, properties=None, required=None):
        return {"name": name, "description": name, "parameters": {"type": "object", "properties": properties or {},
                                                                       "required": required or []}}
    class Fake:
        def __init__(self):
            self.calls = []
        def state(self):
            return {"gold": 2000, "units": [{"id": 5, "type": "lord", "owner": 1, "x": 9, "y": 9},
                                             {"id": 7, "type": "lord", "owner": 2, "x": 1, "y": 1}],
                    "buildings": [{"id": 1, "type": "keep", "x": 9, "y": 9}], "stock": {"apples": 3}}
        def _call(self, name, **args):
            self.calls.append((name, args))
            if name == "commands":
                return [spec("look"), spec("attack"), spec("end_turn")]
            if name == "look":
                return self.state()
            return {"queued": True}
        def end_turn(self, **args):
            self.calls.append(("end_turn", args))
            return {"results": [{"ok": True}], "ticks_run": 200}
    bot = LLMBot(1, "test")
    fake = Fake()
    bot.set_scenario("mvm-rush-v1")
    replies = iter([{"role": "assistant", "content": None, "tool_calls": [
        {"id": "a", "function": {"name": "look", "arguments": '{"x":1,"y":1}'}},
        {"id": "b", "function": {"name": "attack", "arguments": '{"unit_ids":[],"target_id":7}'}}]},
        {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c", "function": {"name": "end_turn", "arguments": '{"note":"remember"}'}}]}])
    seen = []
    def ask(messages):
        seen.append(json.loads(json.dumps(messages)))
        return next(replies)
    bot.ask = ask
    bot.step(fake)
    attack = next(tool["function"] for tool in bot.tools if tool["function"]["name"] == "attack")
    assert "into range" in attack["description"]
    assert fake.calls == [("commands", {}), ("look", {"x": 1, "y": 1}),
                          ("attack", {"unit_ids": [], "target_id": 7})]
    assert seen[1][-3]["content"] is None and len(seen[1][-3]["tool_calls"]) == 2
    assert bot.note == "remember" and bot.turn == 1
    bot.resolved(fake.end_turn())
    assert bot.last == ['attack {"unit_ids": [], "target_id": 7}: ok']
    bot.since = 25
    bot.ask = None
    bot.step(fake)
    assert bot.turn == 2 and bot.since == 25
    assert json.loads(tool_content({"small": "result"})) == {"small": "result"}
    bounded = tool_content({"map": "\\\"" * 10000})
    truncated = json.loads(bounded)
    assert len(bounded) <= TOOL_MESSAGE_CAP and truncated["truncated"] is True
    assert "x0, y0, x1, y1" in truncated["guidance"] and "since" in truncated["guidance"]
    assert truncated["preview"] and json.dumps({"map": "\\\"" * 10000}).startswith(truncated["preview"])
    view = summary(fake.state(), 1)
    assert view["enemy_units"][0]["id"] == 7 and view["my_buildings"]["keep"] == [[1, 9, 9]]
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
        assert abs(spent() - 0.6) < 1e-9
    # Exercise the real request and ledger path without network access.
    from unittest.mock import patch
    import io
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
            "MVM_LLM_USAGE": d + "/usage.jsonl", "MVM_LLM_BUDGET_USD": "1",
            "OPENROUTER_API_KEY": "offline-test"}):
        _spent = None
        request_bot = LLMBot(1, "test/model")
        request_bot.set_scenario("mvm-rush-v1")
        request_bot.match_id = "offline"
        request_bot.tools = []
        body = {"provider": "test-provider", "codex": {"served_model": "synthetic"}, "usage": {"cost": 0.01},
                "choices": [{"message": {"role": "assistant", "content": "ok"}}]}
        def urlopen(request, timeout):
            payload = json.loads(request.data)
            assert payload["model"] == "test/model" and payload["temperature"] == 0
            return io.BytesIO(json.dumps(body).encode())
        with patch("urllib.request.urlopen", side_effect=urlopen):
            request_bot.ask([])
        global RETRY_WAIT
        RETRY_WAIT, attempts = 0, []
        def flaky(request, timeout):
            attempts.append(timeout)
            if len(attempts) == 1:
                raise urllib.error.URLError("down")
            if len(attempts) == 2:
                raise urllib.error.HTTPError(URL, 504, "timeout", {}, None)
            return io.BytesIO(json.dumps(body).encode())
        with patch("urllib.request.urlopen", side_effect=flaky):
            assert request_bot.ask_retrying([])["content"] == "ok" and attempts == [HTTP_TIMEOUT] * 3
        with patch("urllib.request.urlopen", side_effect=urllib.error.HTTPError(URL, 400, "bad", {}, None)):
            try:
                request_bot.ask_retrying([])
                raise AssertionError("4xx retried")
            except urllib.error.HTTPError:
                pass
        with open(os.environ["MVM_LLM_USAGE"]) as ledger:
            assert len(ledger.readlines()) == 2  # failed attempts charge nothing
        with open(os.environ["MVM_LLM_USAGE"]) as ledger:
            record = json.loads(ledger.readline())
        assert record["model"] == "test/model" and record["temperature"] == 0
        assert record["provider"] == "test-provider" and record["codex"] == body["codex"]
        assert record["reference_sha256"] == hashlib.sha256(request_bot.system.encode("utf-8")).hexdigest()
        assert record["reference_version"] == record["reference_sha256"][:12]
        assert request_bot.model_settings() == {
            "model": "test/model", "temperature": 0, "providers": ["test-provider"],
            "reference_sha256": record["reference_sha256"], "reference_version": record["reference_version"],
            "view_version": request_bot.view_version}
        _spent = None
    # A completed league row includes only LLM seats, not scripted seats.
    import mvm_league
    from types import SimpleNamespace
    outcome = {"winner": 1, "reason": "offline"}
    launcher = SimpleNamespace(start=lambda *args: ("offline", {}, "handle"),
                               log=lambda handle: [], stop=lambda handle: None)
    model_bot = LLMBot(1, "test/model")
    model_bot.providers.update(("provider-b", "provider-a"))
    scripted = RushBot(2)
    row = {"match_id": "offline", "scenario": "offline", "seed": 1,
           "p1": "llm:test/model", "p2": "rush"}
    with patch.object(mvm_league, "_players", return_value={1: object(), 2: object()}), \
         patch.object(mvm_league, "make_bot", side_effect=[model_bot, scripted]), \
         patch.object(model_bot, "step"), patch.object(scripted, "step"), \
         patch.object(model_bot, "resolved"), patch.object(scripted, "resolved"), \
         patch.object(mvm_league, "_end", return_value={1: {"match_over": outcome}, 2: {"match_over": outcome}}), \
         patch.object(mvm_league.mvm_replay, "verify"), \
         patch.object(mvm_league.mvm_replay, "slices", return_value=[{"match_over": outcome, "ticks_run": 200}]):
        result, _ = mvm_league.play_match(row, launcher, "offline", {})
    assert result["model_settings"] == {"1": model_bot.model_settings()}
    assert result["model_settings"]["1"]["providers"] == ["provider-a", "provider-b"]
    print("MVM-LLM-BOT PASS")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sdk"))
    demo()
