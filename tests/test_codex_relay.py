import json
import sys
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from eval import codex_relay
from eval.codex_relay import Final, Relay, make_home

# A stand-in for `codex app-server`. The model in it calls the tools named after "call" ("look!" sends broken arguments)
# and otherwise says what its thread contains. Events come in the order the real server sends them: the last call of a
# reply is handed out after the reply is complete, and an error Codex gives itself waits until the other calls are answered.
FAKE = r'''
import json, os, sys
home, threads, pending, count = os.environ["CODEX_HOME"], {}, {}, 0

def out(**message):
    print(json.dumps(message), flush=True)

def note(method, thread, **params):
    out(method=method, params={"threadId": thread, "turnId": "u", **params})

def number():
    global count
    count += 1
    return f"{os.getpid()}-{count}"

def first(name):
    path = os.path.join(home, name + ".mark")
    return not os.path.exists(path) and not open(path, "x").close()

def complete(t):
    note("rawResponse/completed", t, responseId="r" + number(),
         usage={"inputTokens": 100, "cachedInputTokens": 80, "outputTokens": 7, "reasoningOutputTokens": 3})

def fail(t, info):
    note("turn/completed", t, turn={"status": "failed", "error": {"message": "no", "codexErrorInfo": info}})

def think(t):
    thread = threads[t]
    last = thread["history"][-1]
    word, *names = last[1].split() if last[0] == "user" else [""]
    if word == "limit":
        return fail(t, "usageLimitExceeded")
    if word == "drop" and first(word):
        return fail(t, {"responseStreamDisconnected": {"httpStatusCode": None}})
    if word == "die" and first(word):
        os._exit(1)
    if word == "hang" and first(word):
        return
    if word == "other":
        note("model/rerouted", t, fromModel="m", toModel="n", reason="highRiskCyberActivity")
    if word != "call":
        text = json.dumps(thread)
        note("rawResponseItem/completed", t, item={"type": "reasoning"})
        note("rawResponseItem/completed", t, item={"type": "message", "role": "assistant",
                                                   "content": [{"type": "output_text", "text": text}]})
        thread["history"].append(["assistant", text])
        complete(t)
        return note("turn/completed", t, turn={"status": "completed", "error": None})
    thread["calls"] = {}
    for n, name in enumerate(names):
        call, broken = "c" + number(), name.endswith("!")
        name, arguments = name.rstrip("!"), "{bad" if broken else "{}"
        thread["history"].append(["call", call, name])
        note("rawResponseItem/completed", t, item={"type": "function_call", "call_id": call, "name": name, "arguments": arguments})
        if n == len(names) - 1:
            complete(t)
        if broken or name not in thread["tools"]:
            thread["calls"][call] = "codex: bad call"
        else:
            thread["calls"][call] = None
            pending["q" + call] = t, call
            out(id="q" + call, method="item/tool/call", params={"threadId": t, "callId": call, "tool": name, "arguments": {}})
    answered(t)

def answered(t):
    thread = threads[t]
    if None in thread["calls"].values():
        return
    thread["history"] += [["output", call, text] for call, text in thread["calls"].items()] + thread["steered"]
    thread["calls"], thread["steered"] = {}, []
    think(t)

def item(x):
    if x["type"] == "message":
        return [x["role"], x["content"][0]["text"]]
    return ["call", x["call_id"], x["name"]] if x["type"] == "function_call" else ["output", x["call_id"], x["output"]]

for line in sys.stdin:
    m = json.loads(line)
    method, p = m.get("method"), m.get("params") or {}
    t = p.get("threadId")
    if method is None:
        t, call = pending.pop(m["id"])
        threads[t]["calls"][call] = m["result"]["contentItems"][0]["text"]
        answered(t)
    elif method == "account/rateLimits/read":
        used = int(open(os.path.join(home, "used")).read())
        out(id=m["id"], result={"rateLimits": {"limitId": "codex", "primary": {"usedPercent": used, "resetsAt": 9}}})
    elif method == "thread/start":
        t = "t" + number()
        threads[t] = {"thread": t, "system": p["baseInstructions"], "tools": [x["name"] for x in p["dynamicTools"]],
                      "history": [], "calls": {}, "steered": []}
        out(id=m["id"], result={"thread": {"id": t}, "isolatedDynamicTools": p["isolatedDynamicTools"],
                                "instructionSources": []})
    elif method in ("turn/start", "turn/steer"):
        texts = [["user", x["text"]] for x in p["input"]]
        threads[t]["history" if method == "turn/start" else "steered"] += texts
        out(id=m["id"], result={"turn": {"id": "u"}})
        if method == "turn/start":
            think(t)
    elif method == "thread/inject_items":
        threads[t]["history"] += [item(x) for x in p["items"]]
        out(id=m["id"], result={})
    elif "id" in m:
        out(id=m["id"], result={})
'''


@pytest.fixture
def start(tmp_path):
    made = []
    (tmp_path / "fake.py").write_text(FAKE)
    (tmp_path / "used").write_text("40")

    def make(**options):
        options = {"pauses": (0, 0), "timeout": 20, "log": tmp_path / "log.jsonl", **options}
        made.append(Relay(tmp_path, [sys.executable, str(tmp_path / "fake.py")], **options))
        return made[-1]
    yield make
    for relay in made:
        if relay.server:
            relay.server.process.kill()


def tools(*names):
    return [{"type": "function", "function": {"name": n, "description": n, "parameters": {"type": "object"}}} for n in names]


def user(text):
    return {"role": "user", "content": text}


def result(call, text):
    return {"role": "tool", "tool_call_id": call["id"], "content": text}


def ask(relay, messages, names=("build", "look")):
    """Send the request, add the reply to `messages` as the game client does, and return the reply."""
    reply = relay.complete({"model": "codex/m", "messages": messages, "tools": tools(*names)})
    message = reply["choices"][0]["message"]
    messages.append({**message, "content": message["content"] or ""})
    return reply


def seen(messages):
    """What the model's thread held when it last spoke."""
    return json.loads(messages[-1]["content"])


def opened(tmp_path):
    rows = [json.loads(line) for line in (tmp_path / "log.jsonl").read_text().splitlines()]
    return [row["opened"] for row in rows if "opened" in row]


def test_a_game_is_one_thread_with_only_its_own_prompt(start, tmp_path):
    relay = start()
    messages = [{"role": "system", "content": "rules"}, user("call build look")]
    reply = ask(relay, messages)
    calls = messages[-1]["tool_calls"]
    assert [c["function"]["name"] for c in calls] == ["build", "look"]
    assert reply["choices"][0]["finish_reason"] == "tool_calls"
    messages += [result(calls[0], "one"), result(calls[1], "two"), user("next turn")]
    reply = ask(relay, messages)
    thread = seen(messages)
    assert (thread["system"], thread["tools"]) == ("rules", ["build", "look"])
    assert thread["history"] == [["user", "call build look"], ["call", calls[0]["id"], "build"], ["call", calls[1]["id"], "look"],
                                 ["output", calls[0]["id"], "one"], ["output", calls[1]["id"], "two"], ["user", "next turn"]]
    assert reply["choices"][0]["finish_reason"] == "stop"
    assert reply["model"] == "m"
    assert reply["usage"] == {"prompt_tokens": 100, "completion_tokens": 7, "total_tokens": 107, "cost": 0,
                              "prompt_tokens_details": {"cached_tokens": 80}, "completion_tokens_details": {"reasoning_tokens": 3}}
    messages.append(user("and then"))
    ask(relay, messages)
    assert seen(messages)["thread"] == thread["thread"]
    assert opened(tmp_path) == ["new", "goes on", "goes on"]


def test_two_games_with_the_same_start_stay_apart(start):
    relay = start()
    games = [[user("call build")], [user("call build")]]
    for game in games:
        ask(relay, game)
    for name, game in zip("ab", games):
        game.append(result(game[-1]["tool_calls"][0], name))
        ask(relay, game)
    assert [seen(game)["history"][-1][2] for game in games] == ["a", "b"]
    assert seen(games[0])["thread"] != seen(games[1])["thread"]


@pytest.mark.parametrize("last", ["user", "tool"])
def test_a_history_the_client_shortened_opens_a_new_thread(start, tmp_path, last):
    relay = start()
    messages = [{"role": "system", "content": "rules"}, user("call build")]
    ask(relay, messages)
    call = messages[-1]["tool_calls"][0]
    messages += [result(call, "one"), user("call look")]
    ask(relay, messages)
    call = messages[-1]["tool_calls"][0]
    messages += [result(call, "two")] + ([user("next turn")] if last == "user" else [])
    del messages[1:4]  # the oldest turn
    ask(relay, messages)
    assert seen(messages)["system"] == "rules"
    assert seen(messages)["history"] == [["user", "call look"], ["call", call["id"], "look"], ["output", call["id"], "two"]] + (
        [["user", "next turn"]] if last == "user" else [])
    assert opened(tmp_path) == ["new", "goes on", "again"]


def test_a_call_codex_answers_itself_does_not_block_the_reply(start):
    relay = start()
    messages = [user("call build look! fly")]
    ask(relay, messages)
    calls = messages[-1]["tool_calls"]
    assert [c["function"]["name"] for c in calls] == ["build", "look", "fly"]  # the client counts the bad ones as refused
    messages += [result(c, "from the game") for c in calls]
    ask(relay, messages)
    assert [h[2] for h in seen(messages)["history"] if h[0] == "output"] == ["from the game", "codex: bad call", "codex: bad call"]
    messages = [user("call fly")]
    reply = ask(relay, messages)  # nothing for the client to answer, so it gets the reply after that one
    assert reply["choices"][0]["finish_reason"] == "stop"
    assert reply["usage"]["prompt_tokens"] == 200


def test_the_stop_mark_and_the_usage_limit_end_the_run(start, tmp_path):
    relay = start(stop_at=50)
    with pytest.raises(Final) as limit:
        ask(relay, [user("limit")])
    assert limit.value.status == 403
    assert relay.counts["retries"] == 0
    (tmp_path / "used").write_text("50")
    assert relay.status()["used_percent"] == 50
    with pytest.raises(Final, match="stop mark"):
        ask(relay, [user("hello")])
    assert relay.counts["threads"] == 1


@pytest.mark.parametrize("trouble", ["drop", "die", "hang"])
def test_a_lost_thread_is_started_again(start, tmp_path, trouble):
    relay = start(timeout=1 if trouble == "hang" else 20)
    messages = [user("call build")]
    ask(relay, messages)
    call = messages[-1]["tool_calls"][0]
    messages += [result(call, "one"), user(trouble)]
    ask(relay, messages)
    assert seen(messages)["history"] == [["user", "call build"], ["call", call["id"], "build"], ["output", call["id"], "one"],
                                         ["user", trouble]]
    assert opened(tmp_path) == ["new", "again"]
    assert relay.counts["retries"] == 1


def test_a_switch_to_another_model_is_reported_on_every_reply_of_that_turn(start):
    relay = start()
    assert ask(relay, [user("other")])["model"] == "n"
    assert relay.counts["rerouted"] == 1


def test_http_needs_the_token_and_answers_a_repeated_key_once(start):
    class Handler(codex_relay.Handler):
        relay, token = start(), "test-token"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(token="test-token", key="k", data=None):
        body = data or json.dumps({"model": "codex/m", "messages": [user("hello")]}).encode()
        return json.load(urlopen(Request(f"http://127.0.0.1:{server.server_port}/v1/chat/completions", data=body,
                                         headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key})))
    try:
        for bad, status in (({"token": "wrong"}, 401), ({"data": b"{}", "key": "x"}, 400), ({"data": b"{", "key": "y"}, 400)):
            with pytest.raises(HTTPError) as raised:
                post(**bad)
            assert raised.value.code == status
            assert json.load(raised.value)["error"]["message"]
        reply = post()
        assert post() == reply
        assert post(key="other")["id"] != reply["id"]
        assert Handler.relay.counts["replies"] == 2
    finally:
        server.shutdown()
        server.server_close()


def test_the_home_links_the_sign_in_and_takes_no_user_settings(tmp_path):
    source, home = tmp_path / "source", tmp_path / "home"
    source.mkdir()
    (source / "auth.json").write_text("secret")
    (source / "config.toml").write_text("[mcp_servers.x]")
    (source / "AGENTS.md").write_text("be nice")
    (source / "models_cache.json").write_text(json.dumps({"models": [
        {"slug": "m", "use_responses_lite": True, "truncation_policy": {"mode": "tokens", "limit": 10}}]}))
    make_home(home, source, "high")
    assert (home / "auth.json").is_symlink()
    assert sorted(p.name for p in home.iterdir()) == ["auth.json", "catalog.json", "config.toml"]
    assert "mcp_servers" not in (home / "config.toml").read_text()
    assert 'model_reasoning_effort = "high"' in (home / "config.toml").read_text()
    model = json.loads((home / "catalog.json").read_text())["models"][0]
    assert model["use_responses_lite"] is False
    assert model["truncation_policy"]["limit"] == 1_000_000
