"""A match-scoped Python workspace with host-validated, ordered turn submission."""
import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import ConfigDict, Field, create_model

from bridge.commands import SPECS, openai_tools, validate
from bridge.referee import match_order_cap
from crusader import CrusaderError, request_timeout
from repl.runtime import REPLSession, RESTART
from repl.sub_llm import IO_TIMEOUT, SubLLM, billing_usage
from .opponents import LLMOpponent, MalformedTurnForfeit, _trace_span

# Selection is SDK state, not a queued order. Every order names its units explicitly.
ORDERS = SPECS.keys() - {"state", "look", "events", "find_sites", "nearest_legal_point", "report", "building_info",
                         "commands", "health", "ascii_map", "select", "end_turn"}
STRICT = ConfigDict(extra="forbid", strict=True)


def _argument(cmd, key, spec):
    if "enum" in spec:
        return Literal[tuple(spec["enum"])]
    if "items" in spec:
        item = _argument(cmd, key, spec["items"])
        return Annotated[list[item], Field(min_length=spec.get("minItems", 1), max_length=spec.get("maxItems"))]
    if spec["type"] == "boolean":
        return bool
    if key in ("points", "waypoints"):
        return Annotated[int, Field(ge=0, le=399)]
    if key == "qty" and cmd == "trade":  # negative quantities sell
        return Annotated[int, Field(ge=spec["minimum"], lt=0)] | Annotated[int, Field(gt=0, le=spec["maximum"])]
    if key == "qty":
        return Annotated[int, Field(gt=0)]
    return Annotated[int, Field(ge=spec.get("minimum"), le=spec.get("maximum"))]


def _order_model(cmd, spec):
    fields = {k: (_argument(cmd, k, v), ... if k in spec["required"] else None)
              for k, v in spec["properties"].items()}
    return create_model(cmd, __config__=STRICT, cmd=(Literal[cmd], ...), **fields)


def _schemas(scenario):
    schemas = {tool["function"]["name"]: tool["function"]["parameters"]
               for tool in openai_tools(scenario, llm=True)}
    orders = {name: schema for name, schema in schemas.items() if name in ORDERS
              and all(prop.get("enum") != [] for prop in schema["properties"].values())}
    return orders, schemas["find_sites"]["properties"]["building"]["enum"]


def _submission_model(schemas, cap):
    models = tuple(_order_model(cmd, spec) for cmd, spec in schemas.items())
    order = Annotated[Union[models], Field(discriminator="cmd")] if models else dict
    return create_model("TurnSubmission", __config__=STRICT,
                        orders=(list[order], Field(max_length=cap if models else 0)),
                        note=(str, Field(default="", max_length=1000)))


TurnSubmission = _submission_model(_schemas(None)[0], match_order_cap(200))


TOOLS = [{"type": "function", "function": {
    "name": "run_python", "description": "Execute Python in your persistent match REPL.",
    "parameters": {"type": "object", "properties": {"code": {"type": "string"}},
                   "required": ["code"], "additionalProperties": False}}}]


class REPLOpponent(LLMOpponent):
    def __init__(self, model, player=2, *, sandbox="docker", allow_sub_llm=True, max_sub_llm_calls=32,
                 client=None, meter=None, timeout=IO_TIMEOUT, system_prompt=None, **kwargs):
        if model == "mock-scripted":
            from .repl_mock import ScriptedClient
            client, meter, allow_sub_llm = ScriptedClient(), None, False
        elif meter is None:
            raise ValueError("REPL model requires a budget meter")
        elif model not in meter.prices:
            raise ValueError(f"missing explicit pricing for {model}")
        timeout = min(timeout, IO_TIMEOUT)
        if client is not None and hasattr(client, "with_options"):
            client = client.with_options(timeout=timeout, max_retries=0)
        super().__init__(model, player, client=client, meter=meter, timeout=timeout,
                         system_prompt=system_prompt, **kwargs)
        self.sandbox = sandbox
        self.sub = (SubLLM(self.client, model, meter=meter, timeout=timeout, max_sub_llm_calls=max_sub_llm_calls)
                    if allow_sub_llm and meter is not None else None)
        self.results = []
        tools = dict(nearest_legal_point=self._nearest_legal_point, state=self._state, look=self._look, find_sites=self._sites,
                     events=self._events, last_turn_results=lambda: self.results)
        query = ""
        if self.sub:
            tools["llm_query"] = self._query
            query = " llm_query(prompt, max_output_tokens=1024) returns text and shares your budget."
        scenario = self.scenario or {}
        cap = match_order_cap(scenario.get("mvm", scenario).get("slice_ticks", 200))
        schemas, self.site_buildings = _schemas(scenario)
        self.session = REPLSession(tools, _submission_model(schemas, cap),
                                   submission_name="submit_turn", sandbox=sandbox)
        commands = []
        for cmd, schema in schemas.items():
            args = [k + ("" if k in schema["required"] else "?") +
                    ("=" + "|".join(v["enum"]) if "enum" in v else "")
                    for k, v in schema["properties"].items()]
            commands.append(f"{cmd}({', '.join(args)})")
        self.system_prompt += f"""

Use exactly one run_python(code) per response. Variables persist across slices. Only printed output
and errors (limited to 4000 characters each) reach you. Live reads: state(), look(x,y),
nearest_legal_point(x,y), find_sites(building,limit=5,near=None), events(), last_turn_results() or LAST_TURN_RESULTS.{query}
Within {self.max_requests} rounds call submit_turn(orders, note="") once. At most {cap} orders. Use flat dicts, e.g.
submit_turn([dict(cmd="set_tax", level=1)], note="plan"). Use [] to pass. Note limit 1000.
Schema errors allow retry. Check resources yourself. See results next slice. {self.max_consecutive_malformed} consecutive
misses forfeit. Order fields (? optional):
""" + "\n".join(commands)
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.prompt_hash = hashlib.sha256(self.system_prompt.encode()).hexdigest()

    @property
    def sub_llm_calls(self):
        return self.sub.sub_llm_calls if self.sub else 0

    def close(self):
        self.session.close()

    def _state(self):
        state = self.game.state()
        self._tick = state.get("tick")
        return state

    def _look(self, x, y):
        validate("look", dict(x=x, y=y))
        return self.game.look(x=x, y=y)

    def _nearest_legal_point(self, x, y):
        validate("nearest_legal_point", {"x": x, "y": y})
        return self.game.nearest_legal_point(x, y)

    def _sites(self, building, limit=5, near=None):
        args = dict(building=building, limit=limit)
        if near is not None:
            if not isinstance(near, list) or len(near) != 2 or None in near:
                raise ValueError("near must be an (x, y) pair")
            args.update(near_x=near[0], near_y=near[1])
        validate("find_sites", args)
        if building not in self.site_buildings:
            raise ValueError("building unavailable in this scenario")
        return self.game.find_sites(**args)

    def _events(self):
        data = self._fetch_recent_events(self.game) or []
        return data.get("events", []) if isinstance(data, dict) else data

    def _query(self, prompt, max_output_tokens=1024):
        trace = self._queries
        reply = self.sub.llm_query(prompt, max_output_tokens=max_output_tokens, context=self._sub_context)
        trace.append({"prompt": prompt, "reply": reply})
        return reply

    def _dispatch(self, turn):
        self.note = turn.note
        self.results = []
        for order in turn.orders:
            args = order.model_dump(exclude_unset=True)
            cmd = args.pop("cmd")
            try:
                reply = getattr(self.game, cmd)(**args)
                item = {"cmd": cmd, "ok": True, "result": reply}
                if isinstance(reply, dict) and reply.get("ok") is False:
                    item.update(reply)
            except CrusaderError as exc:
                item = {"cmd": cmd, "ok": False, "error": str(exc), "status": exc.status}
            self.results.append(item)

    def resolved(self, result):
        # end_turn returns only queued orders. Preserve immediate refusals in their original slots.
        final = iter(result.get("results") or [])
        for item in self.results:
            if item["ok"]:
                item.update(next(final, {}))

    def _request(self, index, origin):
        self._trim_to_budget(TOOLS)
        if self._input_bound(TOOLS) > self.max_input_tokens:
            raise ValueError("LLM request exceeds input token bound")
        messages, tools = self._prepare_request(TOOLS)
        context = dict(match_id=self.match_id, player=self.player, slice=self._turn - 1,
                       round=index + 1, tick=self._tick, ts=datetime.now(timezone.utc).isoformat())
        self._sub_context = {**context, "subcall": True}
        reserved = None
        if self.meter is not None:
            reserved = self.meter.reserve(self.model, self._reservation_bound(TOOLS), self.max_output_tokens, **context)
        start = time.monotonic()
        response = failure = None
        try:
            with _trace_span(self, self._spans, origin, "model"):
                response = self.client.chat.completions.create(model=self.model, messages=messages, tools=tools,
                                                               max_completion_tokens=self.max_output_tokens, timeout=self.timeout)
            self.request_count += 1
        except Exception as exc:
            failure = exc
            raise
        finally:
            prompt, completion, billing = billing_usage(response, reserved, failure)
            self.actual_prompt_tokens += prompt
            self.actual_completion_tokens += completion
            self.actual_cached_tokens += billing["cached_tokens"]
            if self.meter is not None:
                charge = self.meter.record_actual(self.model, prompt, completion, **billing, **context)
                self.actual_cost += float(charge or 0)
        self._request_context = dict(context, elapsed_ms=round((time.monotonic() - start)*1000),
                                     generation_id=billing["generation_id"], cost=billing["cost"])
        choices = getattr(response, "choices", None)
        if not choices or getattr(choices[0], "message", None) is None:
            raise ValueError("LLM response contains no choice message")
        return choices[0], getattr(response, "usage", None)

    def step(self, game):
        self.game, self._tick = game, None
        self._turn += 1
        self._timing_failed = False
        notice = RESTART if self.session.restart else ""
        self.messages.append({"role": "user", "content": f"{notice} Slice {self._turn}. Note: {self.note}"})
        self._trim_messages()
        for index in range(self.max_requests):
            origin = self._timing_now() if self.timing_clock and self.transcript_path else None
            self._spans = [] if origin is not None else None
            choice, usage = self._request(index, origin)
            message = getattr(choice, "message", None)
            calls = getattr(message, "tool_calls", None) or []
            fn = getattr(calls[0], "function", None) if len(calls) == 1 else None
            try:
                args = json.loads(fn.arguments)
                if (fn.name != "run_python" or not isinstance(args, dict) or set(args) != {"code"}
                        or not isinstance(args["code"], str)):
                    raise ValueError
            except (AttributeError, TypeError, ValueError, RecursionError):
                self.parse_refusals += 1
                raw = [c.model_dump() if hasattr(c, "model_dump") else str(c) for c in calls]
                self._write_transcript(index, choice, message, raw, [], usage)
                break
            call_id = getattr(calls[0], "id", None) or f"call_{index}"
            raw = [{"id": call_id, "type": "function", "function": {"name": fn.name, "arguments": fn.arguments}}]
            self.messages.append({"role": "assistant", "content": getattr(message, "content", None) or "",
                                  "tool_calls": raw})
            self._queries = []
            with request_timeout(IO_TIMEOUT), _trace_span(self, self._spans, origin, "tool", call_index=0):
                result = self.session.exec(args["code"], bindings={"LAST_TURN_RESULTS": self.results})
            output = dict(stdout=result.stdout, stderr=result.stderr, submitted=result.submitted,
                          round=f"{index + 1}/{self.max_requests}")
            if self.session.restart:
                output["notice"] = RESTART
            self.messages.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(output)})
            private = dict(tool_call_id=call_id, result=output, sub_llm=self._queries)
            self._write_transcript(index, choice, message, raw, [private], usage)
            if result.submitted:
                self.consecutive_malformed = 0
                self._dispatch(result.submission)
                return
        self.results = []
        self.consecutive_malformed += 1
        self.messages.append({"role": "user", "content": "Missed submit_turn(). No orders played this slice."})
        if self.consecutive_malformed >= self.max_consecutive_malformed:
            raise MalformedTurnForfeit(f"forfeit: {self.consecutive_malformed} consecutive missed submissions")
