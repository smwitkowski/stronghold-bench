"""SDK-only rush and economy-then-rush players for referee matches."""
import math
import os
import time
from contextlib import contextmanager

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



from .bots import HybridCastleBot, PigSDKBot, RatSDKBot, SnakeSDKBot, StrongholdBot, BotConfig
from .bots.siege_bot import SiegeBot

HybridBot = HybridCastleBot
POLICIES.update({
    "hybrid": HybridCastleBot,
    "rat_sdk": RatSDKBot,
    "snake_sdk": SnakeSDKBot,
    "pig_sdk": PigSDKBot,
    "siege": SiegeBot,
})


def make_opponent(spec, player=2, **kwargs):
    if spec == "cpu": return None
    if spec.startswith("llm:"): return LLMOpponent(spec[4:], player=player, **kwargs)
    if spec.startswith("repl:"): from .repl_opponent import REPLOpponent; return REPLOpponent(spec[5:], player=player, **kwargs)
    try: return POLICIES[spec](player=player)
    except KeyError: raise ValueError(f"unknown opponent: {spec}") from None

NOTE_TOOL = {
    "type": "function",
    "function": {
        "name": "note",
        "description": "Save a persistent scratchpad note (max 1000 chars) remembered across turns for your build order, enemy coordinates, and plan.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Note text to store across turns (truncated to 1000 chars)."},
            },
            "required": ["text"],
        },
    },
}


def default_system_prompt(player, max_requests=6):
    from bridge.commands import GAME_REFERENCE
    return (f"{GAME_REFERENCE}\n\nYou are Player {player} in Stronghold Crusader. "
            f"You may make up to {max_requests} tool-call rounds per turn (max_requests={max_requests}).")

class MalformedTurnForfeit(ValueError):
    pass


_MAX_TIMING_SPANS = 64  # per transcript row; later spans are dropped and read as missing
TIMING_CAPTURE_ENV = "STRONGHOLD_TIMING_CAPTURE"  # "0", "false", "off" or "no" turns client spans off


_MAX_SPAN_MS = 2 ** 53  # larger offsets or durations come from a faulty clock


@contextmanager
def _trace_span(owner, spans, origin, phase, **fields):
    """Measure a client-side wait, including a failed dispatch. No-op unless timing was requested.
    Clock reads and span arithmetic never raise, so the wrapped call's result or exception always
    passes through unchanged."""
    if spans is None:
        yield
        return
    start = owner._timing_now()
    try:
        yield
    finally:
        end = owner._timing_now()
        if start is not None and end is not None and len(spans) < _MAX_TIMING_SPANS:
            try:
                offset, duration = round((start - origin) * 1000), round((end - start) * 1000)
                if max(abs(offset), abs(duration)) > _MAX_SPAN_MS:
                    raise OverflowError("timing span out of range")
            except (OverflowError, ValueError):
                owner._timing_failed = True  # Same as a failed read: drop this turn's unwritten spans.
            else:
                spans.append({"phase": phase, "offset_ms": offset, "duration_ms": duration, **fields})


def _react_view(state):
    """Present each unit once without changing SDK state or older bridge responses."""
    if not isinstance(state, dict) or "own_units" not in state or "enemy_units" not in state:
        return state
    view = {k: v for k, v in state.items() if k not in ("units", "unit_groups", "unit_summary")}
    if "enemy" in view:
        view["enemy"] = {k: v for k, v in view["enemy"].items() if k not in ("units", "unit_groups")}
    return view


class LLMOpponent:
    def __init__(self, model, player=2, client=None, max_messages=48, meter=None,
                 max_input_tokens=114688, max_output_tokens=12288, max_consecutive_malformed=3,
                 max_requests=6, system_prompt=None, timeout=180.0, prompt_caching=True,
                 trim_to_messages=None, scenario=None, transcript_path=None, match_id=None,
                 timing_clock=time.monotonic):
        """timing_clock: a monotonic seconds clock (default time.monotonic) adds private `timing_spans`
        to transcript rows only; prompts, requests, replies and ledgers are unchanged. Pass None, or set
        STRONGHOLD_TIMING_CAPTURE=0 (read here, once), to record nothing."""
        if not model or max_messages < 2:
            raise ValueError("model and at least two context messages are required")
        if trim_to_messages is None:
            trim_to_messages = min(24, max_messages)
        if trim_to_messages < 2 or trim_to_messages > max_messages:
            raise ValueError("trim_to_messages must be between 2 and max_messages")
        if max_input_tokens <= 0 or max_output_tokens <= 0:
            raise ValueError("token limits must be positive")
        if max_consecutive_malformed < 1:
            raise ValueError("max_consecutive_malformed must be positive")
        if max_requests < 1:
            raise ValueError("max_requests must be positive")
        if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive")
        if client is None:
            from openai import OpenAI
            client = OpenAI(max_retries=0, timeout=timeout)
        self.model, self.player, self.client, self.max_messages = model, player, client, max_messages
        self.trim_to_messages = trim_to_messages
        self.meter = meter
        self.max_input_tokens, self.max_output_tokens = max_input_tokens, max_output_tokens
        self.max_consecutive_malformed = max_consecutive_malformed
        self.max_requests = max_requests
        self.timeout = timeout
        self.prompt_caching = bool(prompt_caching)
        self.scenario = scenario
        self.transcript_path = transcript_path
        self.match_id = match_id
        off = os.environ.get(TIMING_CAPTURE_ENV, "").strip().lower() in ("0", "false", "off", "no")
        self.timing_clock = None if off else timing_clock
        self._spans, self._timing_failed = None, False
        self._turn = 0
        self.system_prompt = default_system_prompt(player, max_requests=max_requests) if system_prompt is None else system_prompt
        self.consecutive_malformed = 0
        self.parse_refusals = 0
        self.actual_prompt_tokens = 0
        self.actual_cached_tokens = 0
        self.actual_completion_tokens = 0
        self.actual_cost = 0.0
        self.request_count = 0
        self.note = ""
        self._last_event_seq = 0
        self._last_results = None
        self._last_alert = None
        self._last_ticks_run = None
        self._last_events = None
        self.messages = [{"role": "system", "content": self.system_prompt}] if self.system_prompt else []

    def _fetch_recent_events(self, game):
        if not hasattr(game, "_call"):
            return None
        try:
            ev = game._call("events", since=self._last_event_seq, limit=20)
        except CrusaderError:
            return None
        items = ev.get("events") if isinstance(ev, dict) else ev
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    seq = item.get("seq", item.get("id"))
                    if isinstance(seq, int) and seq >= self._last_event_seq:
                        self._last_event_seq = seq
        if isinstance(ev, dict):
            next_since = ev.get("next_since")
            if isinstance(next_since, int) and next_since > self._last_event_seq:
                self._last_event_seq = next_since
            elif isinstance(last_seq := ev.get("last_seq", ev.get("seq")), int):
                self._last_event_seq = max(self._last_event_seq, last_seq)
        return ev

    def _trim_messages(self):
        if len(self.messages) <= self.max_messages:
            return
        has_system = bool(self.messages) and self.messages[0].get("role") == "system"
        prefix = self.messages[:1] if has_system else []
        body = self.messages[1:] if has_system else self.messages
        keep = max(1, self.trim_to_messages - len(prefix))
        if len(body) > keep:
            cutoff = len(body) - keep
            cutoff = next(
                (i for i in range(cutoff, len(body)) if body[i]["role"] == "user"),
                len(body) - 1,
            )
            body = body[cutoff:]
        self.messages = prefix + body

    def _input_bound(self, tools):
        import json
        payload = json.dumps({"messages": self.messages, "tools": tools}, ensure_ascii=False).encode("utf-8")
        return (len(payload) * 11) // 20 + 4096 + 24 * (len(self.messages) + len(tools))

    def _reservation_bound(self, tools):
        return int(self._input_bound(tools) * 1.5)

    def _aggressive_trim(self):
        """Drop oldest turns (keeping system + recent half, or system + last user turn)."""
        has_system = bool(self.messages) and self.messages[0].get("role") == "system"
        start = 1 if has_system else 0
        user_indices = [i for i in range(start, len(self.messages)) if self.messages[i].get("role") == "user"]
        if len(user_indices) <= 1:
            return False
        # Drop at least the oldest half of user turns, always preserving the latest user turn.
        drop_to = user_indices[max(1, len(user_indices) // 2)]
        self.messages = self.messages[:start] + self.messages[drop_to:]
        return True

    @staticmethod
    def _is_context_length_error(exc):
        status = getattr(exc, "status_code", None)
        name = type(exc).__name__
        if name != "BadRequestError" and status != 400:
            return False
        msg = str(exc).lower()
        return any(k in msg for k in (
            "maximum context length",
            "context length",
            "input length",
            "too many tokens",
            "exceeds the limit",
            "token limit",
        ))

    def _trim_to_budget(self, tools):
        if self._input_bound(tools) <= self.max_input_tokens:
            return
        has_system = bool(self.messages) and self.messages[0].get("role") == "system"
        start = 1 if has_system else 0
        target = int(self.max_input_tokens * 0.75)
        while self._input_bound(tools) > target:
            next_user = next(
                (i for i in range(start + 1, len(self.messages)) if self.messages[i]["role"] == "user"),
                None,
            )
            if next_user is None:
                break
            self.messages = self.messages[:start] + self.messages[next_user:]

    def _uses_explicit_cache_control(self):
        if not self.prompt_caching:
            return False
        name = self.model.lower()
        return any(k in name for k in ("anthropic/", "claude", "google/", "gemini"))

    def _prepare_request(self, tools):
        if not self._uses_explicit_cache_control():
            return self.messages, tools
        ephemeral = {"type": "ephemeral"}
        req_tools = list(tools)
        if req_tools:
            req_tools[-1] = {**req_tools[-1], "cache_control": ephemeral}
        req_messages = [dict(m) for m in self.messages]
        if req_messages and req_messages[0].get("role") == "system" and isinstance(req_messages[0].get("content"), str):
            req_messages[0]["content"] = [
                {"type": "text", "text": req_messages[0]["content"], "cache_control": ephemeral}
            ]
        # Mark the latest stable user/tool message before the final message to cache the rolling prefix.
        start = 1 if req_messages and req_messages[0].get("role") == "system" else 0
        for idx in range(len(req_messages) - 2, start - 1, -1):
            msg = req_messages[idx]
            if msg.get("role") in ("user", "tool") and isinstance(msg.get("content"), str):
                msg["content"] = [{"type": "text", "text": msg["content"], "cache_control": ephemeral}]
                break
        return req_messages, req_tools

    def step(self, game):
        import json
        from bridge.commands import coerce_tool_call, openai_tools
        obs = {"state": _react_view(game.state())}
        self._tick = obs["state"].get("tick") if isinstance(obs["state"], dict) else None
        recent_events = self._fetch_recent_events(game)
        if recent_events is not None:
            obs["recent_events"] = recent_events
        if self.note:
            obs["note"] = self.note
        if self._last_results is not None:
            obs["last_turn_results"] = self._last_results
        if self._last_alert is not None:
            obs["last_turn_alert"] = self._last_alert
        if self._last_ticks_run is not None:
            obs["last_turn_ticks_run"] = self._last_ticks_run
        if self._last_events is not None:
            obs["last_turn_events"] = self._last_events
        self.messages.append({"role": "user", "content": json.dumps(obs, sort_keys=True, default=str)})
        self._trim_messages()
        tools = [*openai_tools(self.scenario, llm=True), NOTE_TOOL]
        allowed_tools = {tool["function"]["name"] for tool in tools}

        turn_had_calls = False
        turn_any_valid = False
        self._turn += 1
        import time
        from datetime import datetime, timezone
        self._timing_failed = False
        for r in range(self.max_requests):
            started = time.monotonic()
            spans = origin = None
            if self.timing_clock is not None and self.transcript_path is not None:
                origin = self._timing_now()
                spans = None if origin is None else []
            self._spans = spans
            context = ({"match_id": self.match_id, "player": self.player, "slice": self._turn - 1,
                        "round": r + 1, "tick": self._tick, "ts": datetime.now(timezone.utc).isoformat()}
                       if self.match_id is not None else {})
            self._trim_to_budget(tools)
            # Estimate tokens from UTF-8 bytes with a framing allowance.
            input_bound = self._input_bound(tools)
            if input_bound > self.max_input_tokens:
                raise ValueError("LLM request exceeds input token bound")
            reserved_charge = None
            if self.meter is not None:
                reserved_charge = self.meter.reserve(self.model, self._reservation_bound(tools), self.max_output_tokens, **context)
            settled = False
            try:
                import time
                retryable = [json.JSONDecodeError]
                non_retryable = []
                try:
                    import openai
                except ImportError:
                    pass
                else:
                    timeout_exc = getattr(openai, "APITimeoutError", None)
                    if isinstance(timeout_exc, type) and issubclass(timeout_exc, Exception):
                        non_retryable.append(timeout_exc)
                    for name in ("APIConnectionError", "InternalServerError", "RateLimitError"):
                        exc_type = getattr(openai, name, None)
                        if isinstance(exc_type, type) and issubclass(exc_type, Exception):
                            retryable.append(exc_type)
                ctx_retried = False
                while True:
                    req_messages, req_tools = self._prepare_request(tools)
                    try:
                        for attempt in range(3):
                            try:
                                with _trace_span(self, spans, origin, "model"):
                                    response = self.client.chat.completions.create(
                                        model=self.model, messages=req_messages, tools=req_tools,
                                        max_completion_tokens=self.max_output_tokens)
                                break
                            except Exception as exc:
                                if (not isinstance(exc, tuple(non_retryable))
                                        and isinstance(exc, tuple(retryable)) and attempt < 2):
                                    with _trace_span(self, spans, origin, "backoff"):
                                        time.sleep(2 ** attempt)
                                    continue
                                raise
                        break
                    except Exception as exc:
                        if not ctx_retried and self._is_context_length_error(exc) and self._aggressive_trim():
                            ctx_retried = True
                            if self.meter is not None and reserved_charge is not None:
                                if hasattr(self.meter, "record_actual"):
                                    # Hand off before writing, so finally never settles this charge again,
                                    # even if the refund write raises after appending (a denied replacement
                                    # too). A write that fails before appending leaves the reservation in
                                    # spend: an over-count, the safe direction for the cap.
                                    refunded, reserved_charge = reserved_charge, None
                                    self.meter.record_actual(
                                        self.model, 0, 0, cost=0, reserved_charge=refunded, **context
                                    )
                                reserved_charge = self.meter.reserve(
                                    self.model, self._reservation_bound(tools), self.max_output_tokens, **context
                                )
                            continue
                        raise
                self.request_count += 1
                usage = getattr(response, "usage", None)
                if usage is not None:
                    prompt_tokens = getattr(usage, "prompt_tokens", None) or 0
                    completion_tokens = getattr(usage, "completion_tokens", None) or 0
                    cost = getattr(usage, "cost", None)
                    extra = getattr(usage, "model_extra", None) or {}
                    if cost is None:
                        cost = extra.get("cost")
                    pt_details = getattr(usage, "prompt_tokens_details", None) or extra.get("prompt_tokens_details")
                    if isinstance(pt_details, dict):
                        cached_tokens = pt_details.get("cached_tokens") or 0
                    else:
                        cached_tokens = getattr(pt_details, "cached_tokens", None) or 0
                    self.actual_prompt_tokens += int(prompt_tokens)
                    self.actual_cached_tokens += int(cached_tokens)
                    self.actual_completion_tokens += int(completion_tokens)
                    if self.meter is not None and hasattr(self.meter, "record_actual"):
                        details = getattr(usage, "cost_details", None) or extra.get("cost_details") or {}
                        billing = {
                            "generation_id": getattr(response, "id", None),
                            "is_byok": extra.get("is_byok"),
                            "upstream_inference_cost": details.get("upstream_inference_cost"),
                            "cached_tokens": int(cached_tokens) if cached_tokens else None,
                            "reserved_charge": reserved_charge,
                            **context,
                        }
                        # Mark settled before writing: a write that raises after appending must not
                        # be settled again in finally. One that fails before appending leaves the
                        # reservation in spend: an over-count, the safe direction for the cap.
                        settled = True
                        recorded = self.meter.record_actual(
                            self.model, int(prompt_tokens), int(completion_tokens), cost=cost,
                            **{key: value for key, value in billing.items() if value is not None})
                        if recorded is not None:
                            self.actual_cost += float(recorded)
                    elif cost is not None:
                        self.actual_cost += float(cost)
                self._request_context = {**context, "elapsed_ms": round((time.monotonic() - started) * 1000),
                                         "cost": cost if usage is not None else None,
                                         "generation_id": getattr(response, "id", None)}
                choices = getattr(response, "choices", None)
                if not choices or getattr(choices[0], "message", None) is None:
                    raise ValueError("LLM response contains no choice message")
            finally:
                if not settled and self.meter is not None and reserved_charge is not None:
                    self.meter.record_actual(self.model, 0, 0, cost=reserved_charge, reserved_charge=reserved_charge, **context)
            choice = choices[0]
            message = choice.message
            truncated = (getattr(choice, "finish_reason", None) == "length" or
                         (usage is not None and (getattr(usage, "completion_tokens", None) or 0) >= self.max_output_tokens))
            calls = message.tool_calls or []
            if truncated:
                print(f"player {self.player}: LLM response truncated")
            assistant_msg = {"role": "assistant", "content": getattr(message, "content", None) or ""}
            if calls:
                assistant_msg["tool_calls"] = [
                    call.model_dump() if hasattr(call, "model_dump") else {
                        "id": getattr(call, "id", f"call_{i}"),
                        "type": "function",
                        "function": {"name": call.function.name, "arguments": call.function.arguments},
                    }
                    for i, call in enumerate(calls)
                ]
            if not calls:
                self._write_transcript(r, choice, message, [], [], usage)
                if truncated and r + 1 < self.max_requests:
                    if not assistant_msg["content"]:
                        assistant_msg["content"] = "[response truncated before emitting tool calls]"
                    self.messages.append(assistant_msg)
                    self.messages.append({"role": "user", "content": "Response hit max_completion_tokens before emitting tool calls; emit your tool calls concisely now."})
                    continue
                if not truncated and r == 0 and r + 1 < self.max_requests:
                    if not assistant_msg["content"]:
                        assistant_msg["content"] = "[empty response]"
                    self.messages.append(assistant_msg)
                    self.messages.append({"role": "user", "content": "No tool call was parsed; invoke tools directly (or call end_turn) rather than writing instructions or JSON in text."})
                    continue
                self.messages.append(assistant_msg)
                break
            self.messages.append(assistant_msg)
            turn_had_calls = True
            req_any_valid = False
            ended = False
            tool_results = []
            try:
                for i, call in enumerate(calls):
                    call_id = getattr(call, "id", f"call_{i}")
                    name = call.function.name
                    try:
                        args = json.loads(call.function.arguments)
                        if not isinstance(args, dict):
                            raise ValueError("arguments must be a JSON object")
                    except (ValueError, TypeError):
                        self.parse_refusals += 1
                        error = "invalid JSON arguments; expected a JSON object"
                        if truncated:
                            error += " (response truncated)"
                        result = {"error": error, "stage": "parse"}
                    else:
                        name, args = coerce_tool_call(name, args)
                        if name not in allowed_tools:
                            self.parse_refusals += 1
                            result = {"error": f"unknown tool: {name}", "stage": "parse"}
                        else:
                            req_any_valid = True
                            turn_any_valid = True
                            try:
                                if name == "end_turn":
                                    ended = True
                                    result = {"ok": True, "message": "Turn ends after tool calls."}
                                elif name == "note":
                                    self.note = str(args.get("text", ""))[:1000]
                                    result = {"ok": True, "note": self.note}
                                else:
                                    with _trace_span(self, spans, origin, "tool", call_index=i):
                                        result = game._call(name, **args)
                                    if name in ("state", "look"):
                                        result = _react_view(result)
                            except CrusaderError as exc:
                                result = {"error": str(exc), "status": exc.status}
                    if not isinstance(result, dict):
                        result = {"result": result}
                    result["round"] = f"{r + 1}/{self.max_requests}"
                    tool_results.append({"tool_call_id": call_id, "result": result})
                    self.messages.append({"role": "tool", "tool_call_id": call_id,
                                          "content": json.dumps(result, default=str)})
            finally:
                self._write_transcript(r, choice, message, assistant_msg["tool_calls"], tool_results, usage)
            if not req_any_valid and truncated and r + 1 < self.max_requests:
                self.messages.append({"role": "user", "content": "Response was truncated; emit your tool calls concisely now."})
                continue
            if ended:
                break

        if turn_had_calls and not turn_any_valid:
            self.consecutive_malformed += 1
            if self.consecutive_malformed >= self.max_consecutive_malformed:
                raise MalformedTurnForfeit(f"forfeit: {self.consecutive_malformed} consecutive malformed tool turns")
        else:
            self.consecutive_malformed = 0

    def _timing_now(self):
        """Read the optional private clock. A failure stops capture for the rest of the turn and drops
        that turn's unwritten spans; it never raises, so play, retries and settlement are unaffected."""
        if self._timing_failed:
            return None
        try:
            value = self.timing_clock()
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("timing clock returned a non-number")
            return value
        except Exception:
            self._timing_failed = True
            return None

    def _write_transcript(self, round_index, choice, message, calls, results, usage):
        if self.transcript_path is None:
            return
        import json
        from pathlib import Path
        extra = getattr(message, "model_extra", None) or {}
        reasoning = None
        for candidate in (
            getattr(message, "reasoning_content", None),
            getattr(message, "reasoning", None),
            extra.get("reasoning_content"),
            extra.get("reasoning"),
        ):
            if candidate is not None:
                reasoning = candidate
                break
        details = getattr(usage, "prompt_tokens_details", None)
        cached = details.get("cached_tokens", 0) if isinstance(details, dict) else getattr(details, "cached_tokens", 0)
        entry = {**self._request_context, "turn": self._turn, "round": round_index + 1, "player": self.player, "model": self.model,
                 "finish_reason": getattr(choice, "finish_reason", None),
                 "content": getattr(message, "content", None), "reasoning": reasoning,
                 "tool_calls": calls, "tool_results": results, "note": self.note,
                 "prompt_tokens": getattr(usage, "prompt_tokens", 0),
                 "cached_tokens": cached, "completion_tokens": getattr(usage, "completion_tokens", 0)}
        if self._spans is not None and not self._timing_failed:
            try:  # Spans must be plain JSON on their own; anything else is dropped, never stringified.
                json.dumps(self._spans, allow_nan=False)
                entry["timing_spans"] = self._spans
            except (TypeError, ValueError, RecursionError):
                pass
        import fcntl
        with Path(self.transcript_path).open("a", encoding="utf-8") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.write(json.dumps(entry, default=str) + "\n")
            stream.flush()

    def resolved(self, result):
        self._last_results = result.get("results") if isinstance(result, dict) else None
        self._last_alert = result.get("alert") if isinstance(result, dict) else None
        self._last_ticks_run = result.get("ticks_run") if isinstance(result, dict) else None
        self._last_events = result.get("events") if isinstance(result, dict) else None
        events = self._last_events
        if isinstance(events, dict):
            events = events.get("events", [])
        if isinstance(events, list):
            for item in events:
                if isinstance(item, dict):
                    seq = item.get("seq", item.get("id"))
                    if isinstance(seq, int):
                        self._last_event_seq = max(self._last_event_seq, seq)
