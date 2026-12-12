"""A Chat Completions endpoint backed by the Codex CLI and the user's ChatGPT subscription (Mac only).

  python3 tools/codex_relay.py [--port 18080] [--jobs 2]          serve http://127.0.0.1:PORT/chat/completions
  ssh -N -R 18080:127.0.0.1:18080 your-bench-host                 let the droplet reach it (its own 127.0.0.1:18080)
  MVM_MODEL_API_URL=http://127.0.0.1:18080/chat/completions OPENROUTER_API_KEY=<relay token> \\
      python3 tools/mvm_league.py play ... with policy llm:codex/<model>   (on the droplet; <model> e.g. gpt-6.1-sol)

Each request becomes one `codex exec --output-schema` run in an empty folder with a read-only sandbox: the
conversation and the tool list go in the prompt, and Codex returns the tool calls to make as JSON, which come back
as an OpenAI-style assistant message with tool_calls. The subscription is not metered per call, so usage.cost is 0;
usage.prompt_tokens carries Codex's own "tokens used" figure. For testing the LLM seat while the OpenRouter key is at
its monthly limit, not for rated runs: Codex adds its own agent prompt (~25k tokens per call) and its own reasoning.
Every request must carry `Authorization: Bearer <token>`, the token in CODEX_RELAY_TOKEN (a random one is made and
printed at start when it is unset); the seat sends its OPENROUTER_API_KEY as that bearer. Without it any local process
(or any process on the droplet while the tunnel is up) could ask Codex to read the Mac's files and return them.
`python3 tools/codex_relay.py --self-test` checks the request/response translation offline.
"""
import argparse
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["calls"], "properties": {"calls": {
    "type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["name", "arguments"],
                               "properties": {"name": {"type": "string"}, "arguments": {"type": "string"}}}}}}
MAX_BODY = 2_000_000
TIMEOUT = float(os.environ.get("CODEX_RELAY_TIMEOUT", "85"))  # keep below the seat's MVM_LLM_HTTP_TIMEOUT (default 90)


def _format_tool(tool: dict) -> str:
    function = tool.get("function", tool)
    parameters = json.dumps(function.get("parameters", {}), separators=(",", ":"))
    return f"- {function['name']}: {function.get('description', '')} parameters: {parameters}"


def _format_message(turn: dict) -> str:
    role = turn.get("role")
    if role == "tool":
        return f"[tool result {turn.get('tool_call_id')}] {turn.get('content')}"
    if role == "assistant" and turn.get("tool_calls"):
        calls = []
        for call in turn["tool_calls"]:
            function = call["function"]
            calls.append(f"{call['id']}: {function['name']}({function['arguments']})")
        return "[assistant called] " + "; ".join(calls)
    return f"[{role}] {turn.get('content')}"


def prompt(payload):
    """The whole request as one Codex prompt."""
    tools = [_format_tool(tool) for tool in payload.get("tools") or []]
    lines = [_format_message(turn) for turn in payload.get("messages", [])]
    return ("You are the decision model for one seat in a game, reached through a tool-calling API. Do not run shell "
            "commands or read files: answer only from the conversation below. Return the tool calls to make next, in "
            "order, as JSON {\"calls\": [{\"name\": ..., \"arguments\": \"<JSON-encoded object>\"}]}. Call several tools "
            "at once when you can. Return an empty list only if you need nothing more.\n\n## Tools\n" + "\n".join(tools)
            + "\n\n## Conversation\n" + "\n".join(lines))


def message(calls):
    """Codex's {"calls": [...]} as an OpenAI assistant message."""
    if not calls:
        return {"role": "assistant", "content": "(no tool calls)"}
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call_{i}", "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
        for i, c in enumerate(calls)]}


def codex_startup_metadata():
    """Read local CLI and config metadata once when the relay starts."""
    try:
        result = subprocess.run(["codex", "--version"], capture_output=True, text=True, timeout=10)
        version = result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        version = None
    try:
        with open(os.path.expanduser("~/.codex/config.toml"), "rb") as source:
            config = tomllib.load(source)
        reasoning = config.get("model_reasoning_effort")
        if not isinstance(reasoning, str):
            reasoning = None
    except (OSError, tomllib.TOMLDecodeError):
        reasoning = None
    return version or None, reasoning


def codex_metadata(requested_model, output, cli_version, config_reasoning):
    """Extract only the served model and reasoning from the CLI header."""
    served = re.search(r"^model:[ \t]*(\S+)", output, re.M)
    reasoning = re.search(r"^reasoning effort:[ \t]*(\S+)", output, re.M)
    return {"cli_version": cli_version, "requested_model": requested_model, "requested_reasoning": None,
            "config_reasoning": config_reasoning, "served_model": served.group(1) if served else None,
            "served_reasoning": reasoning.group(1) if reasoning else None}


CLI_VERSION, CONFIG_REASONING = None, None


def run_codex(payload):
    model = payload.get("model", "codex")
    model = model.split("/", 1)[1] if "/" in model else None  # "codex/<model>"; bare "codex" = Codex's default
    with tempfile.TemporaryDirectory(prefix="codex-relay-") as d:
        schema, out = os.path.join(d, "schema.json"), os.path.join(d, "out.json")
        with open(schema, "w") as f:
            json.dump(SCHEMA, f)
        cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "--output-schema", schema,
               "-o", out] + (["-m", model] if model else []) + [prompt(payload)]
        r = subprocess.run(cmd, cwd=d, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT)
        if r.returncode != 0 or not os.path.exists(out):
            output = r.stderr or r.stdout
            # Codex reports upstream HTTP failures in its diagnostic output.
            status = re.search(r"\b(?:HTTP(?: status)?|status(?: code)?)[:= ]+(401|403|429)\b|\b(401|403|429)\s+(?:Unauthorized|Forbidden|Too Many Requests)\b", output, re.I)
            if status:
                raise UpstreamError(int(status.group(1) or status.group(2)), output.strip())
            raise RuntimeError(f"codex exit {r.returncode}: {output[-300:]}")
        with open(out) as response:
            calls = json.load(response).get("calls", [])
        used = re.search(r"tokens used\s*\n\s*([\d,]+)", r.stdout + r.stderr)
        codex = codex_metadata(model, r.stdout + r.stderr, CLI_VERSION, CONFIG_REASONING)
    return {"choices": [{"message": message(calls)}], "provider": "codex-subscription", "codex": codex,
            "model": codex["served_model"] or model,
            "usage": {"cost": 0, "prompt_tokens": int(used.group(1).replace(",", "")) if used else None,
                      "completion_tokens": None}}


class UpstreamError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    gate = threading.Semaphore(2)
    token = ""

    def do_POST(self):
        try:
            if not authorized(self.headers.get("Authorization", ""), self.token):
                body, status = {"error": "unauthorized"}, 401
                return
            size = int(self.headers.get("Content-Length", 0))
            if size > MAX_BODY:
                body, status = {"error": "request too large"}, 413
                return
            payload = json.loads(self.rfile.read(size))
            with self.gate:
                body, status = run_codex(payload), 200
        except UpstreamError as exc:
            body, status = {"error": str(exc)}, exc.status
        except subprocess.TimeoutExpired:
            body, status = {"error": "codex timed out"}, 504
        except Exception as exc:  # reported to the seat as a server error, which it treats as a skipped turn
            body, status = {"error": f"{type(exc).__name__}: {exc}"[:500]}, 502
        finally:
            self.reply(body, status)

    def reply(self, body, status):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("relay", fmt % args, flush=True)


def authorized(header, token):
    """True when the Authorization header is `Bearer <token>`."""
    return bool(token) and secrets.compare_digest(header.encode(), f"Bearer {token}".encode())


def self_test():
    p = {"model": "codex/gpt-6.1-sol", "tools": [{"type": "function", "function": {"name": "build", "description": "Build",
         "parameters": {"type": "object"}}}], "messages": [{"role": "system", "content": "rules"},
         {"role": "assistant", "tool_calls": [{"id": "a", "function": {"name": "build", "arguments": "{}"}}]},
         {"role": "tool", "tool_call_id": "a", "content": "{\"queued\": true}"}]}
    text = prompt(p)
    assert "- build: Build" in text and "[assistant called] a: build({})" in text and "[tool result a]" in text
    m = message([{"name": "build", "arguments": "{\"x\": 1}"}])
    assert m["tool_calls"][0]["function"] == {"name": "build", "arguments": "{\"x\": 1}"}
    assert message([])["content"] and "tool_calls" not in message([])
    assert authorized("Bearer t0k", "t0k") and not authorized("Bearer x", "t0k") and not authorized("", "")
    assert not authorized("Bearer \u00e9", "t0k")
    metadata = codex_metadata("requested", "model: served-model\nreasoning effort: high\n", "codex 1.0", "medium")
    assert metadata == {"cli_version": "codex 1.0", "requested_model": "requested", "requested_reasoning": None,
                        "config_reasoning": "medium", "served_model": "served-model", "served_reasoning": "high"}
    assert codex_metadata(None, "", None, None)["served_reasoning"] is None
    print("CODEX-RELAY-OFFLINE PASS")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        self_test()
    else:
        CLI_VERSION, CONFIG_REASONING = codex_startup_metadata()
        Handler.gate = threading.Semaphore(a.jobs)
        Handler.token = os.environ.get("CODEX_RELAY_TOKEN") or secrets.token_urlsafe(24)
        print(f"codex relay on http://127.0.0.1:{a.port}/chat/completions, {a.jobs} at a time", flush=True)
        if not os.environ.get("CODEX_RELAY_TOKEN"):
            print(f"relay token (pass as OPENROUTER_API_KEY): {Handler.token}", flush=True)
        with ThreadingHTTPServer(("127.0.0.1", a.port), Handler) as server:
            server.serve_forever()
