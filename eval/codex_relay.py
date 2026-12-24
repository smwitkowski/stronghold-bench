"""A Chat Completions endpoint backed by `codex app-server` and the user's ChatGPT subscription.

  CODEX_RELAY_TOKEN=<token> python3 eval/codex_relay.py [--port 18080] [--jobs 8] [--stop-at 75] [--log calls.jsonl]
  ssh -N -R 18080:127.0.0.1:18080 your-bench-host        the host then reaches it at its own 127.0.0.1:18080
  OPENAI_BASE_URL=http://127.0.0.1:18080 OPENAI_API_KEY=<token> python3 -m eval.skills run ... llm:codex/gpt-6.3-astra

Run it on the machine that is signed in to Codex; the sign-in never leaves it. Each game is one isolated Codex thread,
so the model sees the game's own system prompt, messages and tools and nothing else: no Codex prompt, no shell, no files
and none of the user's Codex settings (the relay makes its own CODEX_HOME, which only links to the sign-in file). The
thread stays open between requests, which keeps the prompt cache warm. When the client drops old messages, or a thread is
lost, the relay starts a new thread from the messages in the request.

A subscription is not billed per call, so usage.cost is 0 and the token counts are the real ones; give the run's price
file zero prices for the model. `--stop-at` is the share of the allowance (in percent, everything on the account counted)
after which the relay answers 403 instead of calling the model, so a run can neither use up the week nor reach the
account's credits; replies already under way still finish. GET /status reports the allowance and the counts so far.

When the service is busy the relay tries again for some minutes, but never longer than the client waits (the openai library
sends its timeout along), so give a long run a long one: llm_options={"timeout": 3600}.

Known differences from a metered API call: there is no output cap (max_completion_tokens is ignored), and the model's
own reasoning stays in its thread between requests.

Every request must carry `Authorization: Bearer <token>`, the token in CODEX_RELAY_TOKEN (a random one is made and
printed at start when it is unset): while the tunnel is up any process on the other host can reach the port.
"""
import argparse
import hashlib
import json
import os
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 4_000_000
PAUSES = (5, 15, 30, 60, 120, 240)  # seconds before each new try after a passing fault: about 8 minutes in all
FRESH = 60  # seconds a reading of the allowance is good for
ANSWER = 60  # seconds in which a working app server answers a request
GRACE = 3  # seconds after a reply in which it hands over the reply's last call
LIMITS = {"usageLimitExceeded", "sessionBudgetExceeded", "apiKeySpendLimitExceeded", "projectSpendLimitExceeded",
          "organizationSpendLimitExceeded", "gatewaySpendLimitExceeded"}
REFUSALS = {"contextWindowExceeded", "modelNotFound", "inferenceHookDenied", "cyberPolicy", "bioPolicy",
            "misalignmentPolicyViolation", "badRequest", "unauthorized"}


class Lost(Exception):
    """The thread cannot go on, but a new one may: a dropped connection, a busy server, a dead process."""


class Final(Exception):
    """Trying again will not help. `status` is what the client gets."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def make_home(home, source, effort):
    """A CODEX_HOME with the user's sign-in (linked, not copied) and none of their settings."""
    home, source = Path(home), Path(source)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    link = home / "auth.json"
    if not link.is_symlink():
        link.symlink_to(source / "auth.json")
    models = json.loads((source / "models_cache.json").read_text(encoding="utf-8"))["models"]
    for model in models:
        # Codex's light request format allows one tool call per reply. The full format allows several, as the API does.
        model["use_responses_lite"] = False
        model["truncation_policy"] = {"mode": "tokens", "limit": 1_000_000}  # never shorten a tool result
    (home / "catalog.json").write_text(json.dumps({"models": models}), encoding="utf-8")
    settings = {"model_catalog_json": str(home / "catalog.json"), "approval_policy": "never",
                "sandbox_mode": "read-only", "web_search": "disabled", "model_verbosity": "medium",
                "model_reasoning_effort": effort, "thread_unload_delay_secs": 0}
    (home / "config.toml").write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in settings.items()), encoding="utf-8")
    return home


class Codex:
    """One `codex app-server` process: JSON-RPC over its stdin and stdout, many threads at once."""

    def __init__(self, command, home):
        self.lock, self.reading, self.last, self.alive = threading.Lock(), threading.Lock(), 0, True
        self.waiting, self.inbox, self.outbox, self.limits, self.read_at = {}, {}, queue.Queue(), {}, 0.0
        folder = Path(home) / "empty"
        folder.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "TMPDIR", "LANG", "SSL_CERT_FILE")}
        with (Path(home) / "app-server.log").open("ab") as errors:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                                            text=True, encoding="utf-8", cwd=folder, env={**env, "CODEX_HOME": str(home)})
        for work in (self._read, self._write):
            threading.Thread(target=work, daemon=True).start()
        self.call("initialize", {"clientInfo": {"name": "stronghold_bench", "title": None, "version": "1"},
                                 "capabilities": {"experimentalApi": True, "requestAttestation": False}})
        self.send({"method": "initialized"})

    def allowance(self, age):
        """The allowance window with the most used up, read at most `age` seconds ago. Every reply updates it too."""
        with self.reading:
            if time.time() - self.read_at > age:
                answer = self.call("account/rateLimits/read", {"excludeResetCreditDetails": True}, local=False)
                self.limits, self.read_at = answer["rateLimits"], time.time()
        return fullest(self.limits)

    def _read(self):
        try:
            for line in self.process.stdout:
                self._route(json.loads(line))
        finally:
            self.process.kill()
            with self.lock:
                self.alive = False
                boxes = [*self.waiting.values(), *self.inbox.values()]
            for box in boxes:
                box.put(None)

    def _write(self):
        """On a thread of its own, so that a server that has stopped reading cannot block the callers."""
        try:
            while True:
                self.process.stdin.write(json.dumps(self.outbox.get()) + "\n")
                self.process.stdin.flush()
        except (OSError, ValueError):
            self.process.kill()

    def _route(self, message):
        params = message.get("params") or {}
        if "method" not in message:
            box = self.waiting.pop(message.get("id"), None)
        elif message["method"] == "account/rateLimits/updated":
            box, new = None, params["rateLimits"]
            if new.get("primary") and new.get("limitId") == self.limits.get("limitId"):
                self.limits, self.read_at = new, time.time()
        else:
            box = self.inbox.get(params.get("threadId"))
        if box is not None:
            box.put(message)

    def send(self, message):
        if not self.alive:
            raise Lost("codex app-server stopped")
        self.outbox.put(message)

    def ask(self, method, params):
        """Send a request. Its answer comes in the box returned."""
        box = queue.Queue()
        with self.lock:
            self.last += 1
            number = self.last
            self.waiting[number] = box
        self.send({"id": number, "method": method, "params": params})
        return box

    def call(self, method, params, local=True):
        """`local`: the server can answer without the network, so no answer means that it is stuck. It is then killed, and the
        next request starts a new one."""
        try:
            answer = self.ask(method, params).get(timeout=ANSWER)
        except queue.Empty:
            if local:
                self.process.kill()
            else:
                self.call("thread/loaded/list", {})  # is it the network, or is the server stuck?
            raise Lost(f"{method}: no answer in {ANSWER} s") from None
        if answer is None:
            raise Lost("codex app-server stopped")
        if "error" in answer:
            raise Lost(f"{method}: {json.dumps(answer['error'])[:400]}")
        return answer["result"]


def fullest(limits):
    windows = [w for w in (limits.get("primary"), limits.get("secondary")) if w]
    return max(windows, key=lambda w: w["usedPercent"], default={})


def plain(message):
    """The parts of a chat message the model sees, in one fixed form."""
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content)
    out = {"role": message["role"], "content": content or ""}
    if message.get("tool_calls"):
        out["tool_calls"] = [[c["id"], c["function"]["name"], c["function"]["arguments"]] for c in message["tool_calls"]]
    if message["role"] == "tool":
        out["tool_call_id"] = message["tool_call_id"]
    return out


def items(messages):
    """Chat messages as the Responses items a new thread starts from."""
    out = []
    for m in messages:
        if m["role"] == "tool":
            out.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
            continue
        if m["content"]:
            kind = "output_text" if m["role"] == "assistant" else "input_text"
            out.append({"type": "message", "role": m["role"], "content": [{"type": kind, "text": m["content"]}]})
        out += [{"type": "function_call", "call_id": i, "name": n, "arguments": a} for i, n, a in m.get("tool_calls", [])]
    return out


def fault(error):
    """A failed turn as the exception that says what to do next."""
    info = (error or {}).get("codexErrorInfo")
    name = info if isinstance(info, str) else next(iter(info or {}), "other")
    text = f"{name}: {(error or {}).get('message', '')}"[:500]
    if name == "contextWindowExceeded":
        text = f"maximum context length, {text}"  # the words clients look for before they drop old messages
    return Final(403, text) if name in LIMITS else Final(400, text) if name in REFUSALS else Lost(text)


class Talk:
    """One game's conversation, held open as one Codex thread."""

    def __init__(self, codex, model, tools, messages, effort):
        self.codex, self.turn, self.pending, self.key, self.asked = codex, None, {}, None, model
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        started = codex.call("thread/start", {
            "model": model, "ephemeral": True, "isolatedDynamicTools": True, "environments": [],
            "baseInstructions": system, "developerInstructions": "", "approvalPolicy": "never", "sandbox": "read-only",
            "experimentalRawEvents": True, "dynamicTools": [
                {"type": "function", "name": f["name"], "description": f.get("description", ""),
                 "inputSchema": f.get("parameters") or {"type": "object", "properties": {}}}
                for f in (t["function"] for t in tools)]})
        if started.get("isolatedDynamicTools") is not True or started.get("instructionSources"):
            raise Final(500, "this Codex version does not isolate threads")
        self.thread, self.effort = started["thread"]["id"], effort
        self.inbox = codex.inbox[self.thread] = queue.Queue()

    def start(self, messages, left):
        """Open a turn. A last message from the user is the turn's input; what comes before it is history."""
        self.model = self.asked  # Codex reports a switch to another model once per turn
        last = messages[-1:] if messages and messages[-1]["role"] == "user" else []
        history = messages[:len(messages) - len(last)]
        if history:
            self.codex.call("thread/inject_items", {"threadId": self.thread, "items": items(history)})
        left()
        self.turn = self.codex.call("turn/start", {"threadId": self.thread, "effort": self.effort,
                                                   "input": [text_input(m) for m in last]})["turn"]["id"]

    def add(self, messages, left):
        """Give the model what is new. `left` raises when the client no longer waits, and then the model is not asked."""
        if self.turn is None:
            return self.start(messages, left)
        # Codex puts steered text after the tool results of the reply it is waiting on, so steer first, then answer.
        for m in messages:
            if m["role"] == "user":
                self.codex.call("turn/steer", {"threadId": self.thread, "expectedTurnId": self.turn, "input": [text_input(m)]})
        left()
        results = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
        pending, self.pending = self.pending, {}
        for call, request in pending.items():
            self.codex.send({"id": request, "result": {"success": True, "contentItems": [
                {"type": "inputText", "text": results.get(call, "")}]}})

    def read(self, timeout):
        """The model's next reply: {text, calls, response, usage, open, model}. `open` is False when the reply is complete but
        its thread must not go on: Codex has answered one of the calls itself (an unknown tool, or arguments it cannot read),
        so the thread holds Codex's words where the client's belong, or the server has stopped."""
        end, calls, done = time.monotonic() + timeout, [], False
        reply = {"text": "", "calls": calls, "response": None, "usage": None, "open": True}
        while True:
            left = end - time.monotonic()
            try:
                message = self.inbox.get(timeout=max(0.0, min(left, GRACE) if done and calls else left))
            except queue.Empty:
                message = None
            if message is None:
                if done:
                    return {**reply, "open": False, "model": self.model}
                raise Lost(f"no reply in {timeout:.0f} s" if self.codex.alive else "codex app-server stopped")
            method, params = message["method"], message.get("params") or {}
            if params.get("turnId", self.turn) != self.turn:
                continue  # the history a thread starts from comes back as events of another turn
            if method == "rawResponseItem/completed":
                if done and calls:  # Codex's own answer to a call
                    return {**reply, "open": False, "model": self.model}
                item = params["item"]
                if item["type"] == "function_call":
                    done = False
                    calls.append([item["call_id"], item["name"], item["arguments"]])
                elif item["type"] == "message" and item["role"] == "assistant":
                    reply["text"] += "".join(part.get("text", "") for part in item["content"])
            elif method == "item/tool/call":
                self.pending[params["callId"]] = message["id"]
            elif method == "rawResponse/completed":
                done, reply["response"] = True, params["responseId"]
                reply["usage"] = add_usage(reply["usage"], params["usage"])
            elif method == "model/rerouted":
                self.model = params["toModel"]
            elif method == "turn/completed":
                self.turn = None
                if params["turn"]["status"] != "completed":
                    raise fault(params["turn"].get("error"))
                return {**reply, "open": not calls, "model": self.model}
            if done and calls and all(call[0] in self.pending for call in calls):
                return {**reply, "model": self.model}

    def close(self):
        """Have Codex drop the thread. Nothing depends on its answers, so nobody waits for them."""
        self.codex.inbox.pop(self.thread, None)
        try:
            if self.turn is not None:
                self.codex.ask("turn/interrupt", {"threadId": self.thread, "turnId": self.turn})
            self.codex.ask("thread/unsubscribe", {"threadId": self.thread})
        except Lost:
            pass


def text_input(message):
    return {"type": "text", "text": message["content"], "text_elements": []}


def add_usage(before, new):
    new = new or {}
    return {k: (before or {}).get(k, 0) + (new.get(k) or 0)
            for k in ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens")}


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class Relay:
    def __init__(self, home, command=("codex", "app-server"), effort="medium", jobs=8, stop_at=75.0, timeout=900.0, log=None,
                 pauses=PAUSES, keep=None):
        """`keep`: how many threads stay open between requests, by default enough for several per game."""
        self.home, self.command, self.effort, self.stop_at = home, list(command), effort, stop_at
        self.timeout, self.log, self.pauses, self.keep = timeout, log, pauses, keep or max(64, 4 * jobs)
        self.gate, self.lock, self.starting = threading.Semaphore(jobs), threading.Lock(), threading.Lock()
        self.talks, self.answers, self.server = [], OrderedDict(), None  # talks: the one used longest ago first
        if log:
            open(log, "a", encoding="utf-8").close()  # a wrong path should stop the start, not a game
        self.counts = {"replies": 0, "failures": 0, "retries": 0, "rerouted": 0, "threads": 0, "input": 0, "cached": 0,
                       "output": 0, "reasoning": 0}

    def codex(self):
        """The running app server; a new one if the last has died."""
        with self.starting:
            if self.server is None or not self.server.alive:
                self.server = Codex(self.command, self.home)
            return self.server

    def status(self):
        codex = self.codex()
        window = codex.allowance(0)
        with self.lock:
            return {"used_percent": window.get("usedPercent"), "stop_at": self.stop_at, "resets_at": window.get("resetsAt"),
                    "limit_reached": codex.limits.get("rateLimitReachedType"), "open_talks": len(self.talks), **self.counts}

    def check(self):
        used = self.codex().allowance(FRESH).get("usedPercent")
        if used is None or used >= self.stop_at:
            raise Final(403, f"Codex allowance at {used}%, stop mark {self.stop_at}%")

    def take(self, key):
        """An open thread that holds exactly this conversation, if there is one. (Two conversations with the very same words
        may get each other's; the words are all that a client sends, and tool calls have ids of their own.)"""
        with self.lock:
            talk = next((t for t in self.talks if t.key == key), None)
            if talk:
                self.talks.remove(talk)
            return talk

    def trim(self):
        """Close the threads used longest ago: of finished games, and of conversations the client has shortened since."""
        with self.lock:
            cut = max(0, len(self.talks) - self.keep)
            old, self.talks = self.talks[:cut], self.talks[cut:]
        for talk in old:
            talk.close()

    def complete(self, payload, patience=float("inf")):
        """One chat completion. `patience`: how many seconds the client will wait for it."""
        model, started, tries = payload["model"].split("/", 1)[-1], time.time(), 0  # "codex/<model>"
        tools, messages = payload.get("tools") or [], [plain(m) for m in payload["messages"]]
        cut = max((i + 1 for i, m in enumerate(messages) if m["role"] == "assistant"), default=0)
        talk = self.take(digest(model, tools, messages[:cut])) if cut else None
        opened = "goes on" if talk else "again" if cut else "new"

        def left():
            """How many seconds the client will still wait."""
            rest = started + patience - time.time()
            if rest <= 0:
                raise Final(504, "the client has stopped waiting")
            return rest
        with self.gate:
            waited = time.time() - started
            while True:
                try:
                    left()
                    self.check()
                    left()
                    if talk is None:
                        self.trim()
                        self.count(threads=1)
                        talk = Talk(self.codex(), model, tools, messages, self.effort)
                        talk.start([m for m in messages if m["role"] != "system"], left)
                    else:
                        talk.add(messages[cut:], left)
                    reply = talk.read(min(self.timeout, left()))
                    break
                except (Lost, Final) as exc:
                    if talk is not None:
                        talk.close()
                    talk, final = None, isinstance(exc, Final) or tries == len(self.pauses)
                    self.count(**{"failures" if final else "retries": 1})
                    self.record({"error": str(exc), "final": final, "try": tries + 1})
                    if final:
                        raise
                    opened = "again"
                    time.sleep(min(self.pauses[tries], max(0.0, started + patience - time.time())))
                    tries += 1
        message = {"role": "assistant", "content": reply["text"] or None}
        if reply["calls"]:
            message["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": a}}
                                     for i, n, a in reply["calls"]]
        usage = reply["usage"] or add_usage(None, None)
        if reply["open"]:
            talk.key = digest(model, tools, [*messages, plain(message)])
            with self.lock:
                self.talks.append(talk)
        else:
            talk.close()
        self.count(replies=1, rerouted=int(reply["model"] != model), input=usage["inputTokens"], cached=usage["cachedInputTokens"],
                   output=usage["outputTokens"], reasoning=usage["reasoningOutputTokens"])
        finish = "tool_calls" if reply["calls"] else "stop"
        self.record({"thread": talk.thread, "opened": opened, "model": reply["model"], "effort": talk.effort,
                     "response": reply["response"], "input": usage["inputTokens"], "cached": usage["cachedInputTokens"],
                     "output": usage["outputTokens"], "reasoning": usage["reasoningOutputTokens"], "calls": len(reply["calls"]),
                     "finish": finish, "seconds": round(time.time() - started, 2), "queued": round(waited, 2), "tries": tries + 1,
                     "open": reply["open"], "used_percent": fullest(talk.codex.limits).get("usedPercent")})
        return {"id": reply["response"], "object": "chat.completion", "created": int(time.time()),
                "model": reply["model"], "provider": "codex-subscription",
                "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                "usage": {"prompt_tokens": usage["inputTokens"], "completion_tokens": usage["outputTokens"],
                          "total_tokens": usage["inputTokens"] + usage["outputTokens"], "cost": 0,
                          "prompt_tokens_details": {"cached_tokens": usage["cachedInputTokens"]},
                          "completion_tokens_details": {"reasoning_tokens": usage["reasoningOutputTokens"]}}}

    def once(self, key, payload, patience=float("inf")):
        """`complete`, but a request sent again with the same key gets the first one's reply."""
        if not key:
            return self.complete(payload, patience)
        key = digest(key, payload)
        with self.lock:
            job, mine = self.answers.get(key), key not in self.answers
            if mine:
                job = self.answers[key] = Future()
                while len(self.answers) > 2000:
                    self.answers.popitem(last=False)
        if mine:
            try:
                job.set_result(self.complete(payload, patience))
            except Exception as exc:
                job.set_exception(exc)
                with self.lock:
                    self.answers.pop(key, None)  # whoever asks after a failure gets a new try
        return job.result()

    def count(self, **more):
        with self.lock:
            for name, n in more.items():
                self.counts[name] += n

    def record(self, row):
        if self.log:
            try:
                with self.lock, open(self.log, "a", encoding="utf-8") as out:
                    out.write(json.dumps({"ts": round(time.time(), 2), **row}) + "\n")
            except OSError as exc:  # a full disk must not cost the client its reply
                print(f"codex relay: cannot write the log: {exc}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    relay, token = None, ""

    def do_POST(self):
        patience = self.headers.get("X-Stainless-Read-Timeout") or "inf"  # the openai library's own timeout, in seconds
        self.answer(lambda: self.relay.once(self.headers.get("Idempotency-Key"), self.payload(), float(patience)))

    def do_GET(self):
        self.answer(self.relay.status)

    def payload(self):
        size = int(self.headers.get("Content-Length", 0))
        if size > MAX_BODY:
            raise Final(413, "request too large")
        return json.loads(self.rfile.read(size))

    def answer(self, work):
        try:
            if not authorized(self.headers.get("Authorization", ""), self.token):
                raise Final(401, "unauthorized")
            body, status = work(), 200
        except Final as exc:
            body, status = {"error": {"message": str(exc)}}, exc.status
        except (KeyError, TypeError, ValueError) as exc:
            body, status = {"error": {"message": f"{type(exc).__name__}: {exc}"[:500]}}, 400
        except Exception as exc:
            body, status = {"error": {"message": f"{type(exc).__name__}: {exc}"[:500]}}, 502
        data = json.dumps(body).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass  # the client went away; an answer with a key is kept for its next try

    def log_message(self, fmt, *args):
        pass


def authorized(header, token):
    """True when the Authorization header is `Bearer <token>`."""
    return bool(token) and secrets.compare_digest(header.encode(), f"Bearer {token}".encode())


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--jobs", type=int, default=8, help="replies at a time")
    ap.add_argument("--effort", default="medium", help="reasoning effort")
    ap.add_argument("--stop-at", type=float, default=75.0, help="percent of the allowance that ends the run")
    ap.add_argument("--timeout", type=float, default=900.0, help="seconds to wait for one reply before trying again")
    ap.add_argument("--log", help="append one JSON line per reply here (token counts and times, no text)")
    ap.add_argument("--codex-home", default=os.environ.get("CODEX_HOME") or "~/.codex", help="where the sign-in is")
    a = ap.parse_args()
    Handler.token = os.environ.get("CODEX_RELAY_TOKEN") or secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix="codex-relay-") as home:
        make_home(home, Path(a.codex_home).expanduser(), a.effort)
        Handler.relay = Relay(home, effort=a.effort, jobs=a.jobs, stop_at=a.stop_at, timeout=a.timeout, log=a.log)
        print(f"codex relay on http://127.0.0.1:{a.port}, {json.dumps(Handler.relay.status())}", flush=True)
        if not os.environ.get("CODEX_RELAY_TOKEN"):
            print(f"relay token (the client's API key): {Handler.token}", flush=True)
        ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
