import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from env.opponents import LLMOpponent
from eval import codex_relay
from eval.codex_relay import Final, Relay, make_home

# A stand-in for `codex app-server`. The model in it calls the tools named after "call" ("look!" sends broken arguments)
# and otherwise says what its thread contains. Events come as the real server sends them: the last call of a reply is handed
# out after the reply is complete, every call's result comes back as an event once the calls before it have theirs, and the
# history put into a thread comes back too, as events of another turn. It lists what it was sent in the file "asked", and
# takes a second for the request named in the file "slow".
FAKE = r'''
import json, os, sys, time
home, threads, pending, count = os.environ["CODEX_HOME"], {}, {}, 0

def out(**message):
    print(json.dumps(message), flush=True)

def note(method, thread, **params):
    out(method=method, params={"threadId": thread, "turnId": threads[thread]["turn"], **params})

def limits():
    used = [{"usedPercent": int(n), "resetsAt": 9} for n in open(os.path.join(home, "used")).read().split()]
    return {"rateLimits": {"limitId": "codex", **dict(zip(("primary", "secondary"), used))}}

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
    out(method="account/rateLimits/updated", params=limits())

def end(t, status, error=None):
    out(method="turn/completed", params={"threadId": t, "turn": {"id": threads[t]["turn"], "status": status, "error": error}})

def fail(t, info):
    end(t, "failed", {"message": "no", "codexErrorInfo": info})

def think(t):
    thread = threads[t]
    last = thread["history"][-1]
    word, *names = last[1].split() if last[0] == "user" else [""]
    if word == "limit":
        return fail(t, "usageLimitExceeded")
    if word == "full":
        return fail(t, "contextWindowExceeded")
    if word == "drop" and first(word):
        return fail(t, {"responseStreamDisconnected": {"httpStatusCode": None}})
    if word == "die" and first(word):
        os._exit(1)
    if word == "stuck" and first(word):
        time.sleep(1000)
    if word == "hang" and first(word) or word == "silent":
        return
    if word == "other":
        note("model/rerouted", t, fromModel="m", toModel="n", reason="highRiskCyberActivity")
        word, *names = names
    if word != "call":
        text = "same" if word == "same" else json.dumps({**thread, "open": list(threads)})
        note("rawResponseItem/completed", t, item={"type": "reasoning"})
        note("rawResponseItem/completed", t, item={"type": "message", "role": "assistant",
                                                   "content": [{"type": "output_text", "text": text}]})
        thread["history"].append(["assistant", text])
        complete(t)
        return end(t, "completed")
    for n, name in enumerate(names):
        call, broken = "c" + number(), name.endswith("!")
        name, arguments = name.rstrip("!"), "{bad" if broken else "{}"
        thread["history"].append(["call", call, name])
        note("rawResponseItem/completed", t, item={"type": "function_call", "call_id": call, "name": name, "arguments": arguments})
        if n == len(names) - 1:
            complete(t)
            if name == "leave":
                os._exit(1)
        if broken or name not in thread["tools"]:
            thread["calls"][call] = "codex: bad call"
        else:
            thread["calls"][call] = None
            pending["q" + call] = t, call
            out(id="q" + call, method="item/tool/call", params={"threadId": t, "turnId": thread["turn"], "callId": call,
                                                                "tool": name, "arguments": {}})
    answered(t)

def answered(t):
    thread = threads[t]
    for call, text in list(thread["calls"].items()):
        if text is None:
            return
        del thread["calls"][call]
        thread["history"].append(["output", call, text])
        note("rawResponseItem/completed", t, item={"type": "function_call_output", "call_id": call, "output": text})
    thread["history"] += thread["steered"]
    thread["steered"] = []
    think(t)

def item(x):
    if x["type"] == "message":
        return [x["role"], x["content"][0]["text"]]
    return ["call", x["call_id"], x["name"]] if x["type"] == "function_call" else ["output", x["call_id"], x["output"]]

for line in sys.stdin:
    m = json.loads(line)
    method, p = m.get("method"), m.get("params") or {}
    t = p.get("threadId")
    with open(os.path.join(home, "asked"), "a") as asked:
        print(method or "result", file=asked)
    if method and method == open(os.path.join(home, "slow")).read():
        time.sleep(1)
    if method is None:
        t, call = pending.pop(m["id"])
        threads[t]["calls"][call] = m["result"]["contentItems"][0]["text"]
        answered(t)
    elif method == "account/rateLimits/read":
        out(id=m["id"], result=limits())
    elif method == "thread/start":
        t = "t" + number()
        threads[t] = {"thread": t, "system": p["baseInstructions"], "tools": [x["name"] for x in p["dynamicTools"]],
                      "history": [], "calls": {}, "steered": [], "turn": None}
        out(id=m["id"], result={"thread": {"id": t}, "isolatedDynamicTools": p["isolatedDynamicTools"],
                                "instructionSources": []})
    elif method in ("turn/start", "turn/steer"):
        texts = [["user", x["text"]] for x in p["input"]]
        threads[t]["history" if method == "turn/start" else "steered"] += texts
        if method == "turn/start":
            threads[t]["turn"] = "u" + number()
        out(id=m["id"], result={"turn": {"id": threads[t]["turn"]}})
        if method == "turn/start":
            think(t)
    elif method == "thread/inject_items":
        threads[t]["history"] += [item(x) for x in p["items"]]
        for x in p["items"]:
            note("rawResponseItem/completed", t, turnId="auto-compact-0", item=x)
        out(id=m["id"], result={})
    elif method == "thread/unsubscribe":
        del threads[t]
        out(id=m["id"], result={})
    elif "id" in m:
        out(id=m["id"], result={})
'''


@pytest.fixture
def start(tmp_path):
    made = []
    (tmp_path / "fake.py").write_text(FAKE)
    (tmp_path / "used").write_text("40")
    (tmp_path / "slow").write_text("")

    def make(**options):
        options = {"pauses": (0, 0), "timeout": 20, "log": tmp_path / "log.jsonl", **options}
        made.append(Relay(tmp_path, [sys.executable, str(tmp_path / "fake.py")], **options))
        return made[-1]
    yield make
    for relay in made:
        if relay.server:
            relay.server.process.kill()


@pytest.fixture
def serve(start):
    servers = []

    def make(**options):
        relay = start(**options)
        handler = type("Handler", (codex_relay.Handler,), {"relay": relay, "token": "test-token"})
        servers.append(ThreadingHTTPServer(("127.0.0.1", 0), handler))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return relay, f"http://127.0.0.1:{servers[-1].server_port}"
    yield make
    for server in servers:
        server.shutdown()
        server.server_close()


def until(condition):
    end = time.time() + 15
    while not condition():
        assert time.time() < end
        time.sleep(0.02)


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


def test_two_games_with_the_same_words_so_far_both_go_on(start, tmp_path):
    relay = start()
    games = [[user("same")], [user("same")]]
    for game in games:
        ask(relay, game)
    for name, game in zip("ab", reversed(games)):
        game.append(user(name))
        ask(relay, game)
    assert [seen(game)["history"] for game in games] == [[["user", "same"], ["assistant", "same"], ["user", n]] for n in "ba"]
    assert opened(tmp_path) == ["new", "new", "goes on", "goes on"]


def test_the_threads_used_longest_ago_are_closed(start, tmp_path):
    relay = start(keep=1)
    games = [[user(name)] for name in "abc"]
    for game in games:
        ask(relay, game)
    assert seen(games[2])["open"] == [seen(games[1])["thread"], seen(games[2])["thread"]]
    games[0].append(user("more"))
    ask(relay, games[0])
    assert [h[0] for h in seen(games[0])["history"]] == ["user", "assistant", "user"]
    assert opened(tmp_path) == ["new", "new", "new", "again"]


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


def test_history_that_comes_back_as_events_is_not_the_reply(start):
    relay = start()
    call = {"id": "c0", "type": "function", "function": {"name": "look", "arguments": "{}"}}
    messages = [user("call look"), {"role": "assistant", "content": "old words", "tool_calls": [call]}, result(call, "one"),
                user("call build")]
    message = ask(relay, messages)["choices"][0]["message"]
    assert message["content"] is None
    assert [c["function"]["name"] for c in message["tool_calls"]] == ["build"]


@pytest.mark.parametrize("names", ["build look! fly", "look! build", "fly"])
def test_a_call_codex_answers_itself_gets_the_games_answer(start, tmp_path, monkeypatch, names):
    monkeypatch.setattr(codex_relay, "GRACE", 0.2)
    relay, messages = start(timeout=8), [user(f"call {names}")]
    relay.codex()
    started = time.time()
    ask(relay, messages)
    assert time.time() - started < 5  # it does not wait for a call that Codex keeps to itself
    assert messages[-1]["content"] == ""  # nor take what the model says next into this reply
    calls = messages[-1]["tool_calls"]
    assert [c["function"]["name"] for c in calls] == [n.rstrip("!") for n in names.split()]  # the client counts bad ones too
    messages += [result(c, "from the game") for c in calls]
    ask(relay, messages)
    thread = seen(messages)
    assert [h[2] for h in thread["history"] if h[0] == "output"] == ["from the game"] * len(calls)
    assert thread["open"] == [thread["thread"]]  # the thread with Codex's own words is closed
    assert opened(tmp_path) == ["new", "again"]


def test_the_usage_limit_ends_the_run_at_once(start):
    relay = start()
    with pytest.raises(Final) as limit:
        ask(relay, [user("limit")])
    assert limit.value.status == 403
    assert relay.counts["retries"] == 0


def test_the_stop_mark_follows_the_account(start, tmp_path, monkeypatch):
    def used(numbers):
        (tmp_path / "used").write_text(numbers)
    relay = start(stop_at=50)
    ask(relay, [user("hello")])
    used("10 50")  # the first window is nearly unused, the second is at the mark
    ask(relay, [user("hello")])  # the last reading still counts, and this reply brings a new one
    with pytest.raises(Final, match="stop mark"):
        ask(relay, [user("hello")])
    assert relay.counts["threads"] == 2
    monkeypatch.setattr(codex_relay, "FRESH", 0)
    used("1 2")  # a new week: nothing has come from Codex, so the relay has to ask
    ask(relay, [user("hello")])
    used("50")
    with pytest.raises(Final, match="stop mark"):
        ask(relay, [user("hello")])
    assert relay.status()["used_percent"] == 50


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


def test_a_reply_that_is_complete_outlives_its_server(start, tmp_path):
    relay, messages = start(), [user("call build leave")]
    names = ("build", "leave")
    assert ask(relay, messages, names)["usage"]["total_tokens"] == 107
    messages += [result(c, "from the game") for c in messages[-1]["tool_calls"]]
    ask(relay, messages, names)
    assert [h[0] for h in seen(messages)["history"]] == ["user", "call", "call", "output", "output"]
    assert opened(tmp_path) == ["new", "again"]
    assert relay.counts["retries"] == 0


@pytest.mark.parametrize("fresh", [60, 0])  # 0: the first thing each request does is to read the allowance
def test_a_server_that_stops_reading_is_replaced(start, tmp_path, monkeypatch, fresh):
    relay = start()
    relay.codex()
    monkeypatch.setattr(codex_relay, "ANSWER", 2)
    monkeypatch.setattr(codex_relay, "FRESH", fresh)
    games = [[user("stuck")], [{"role": "system", "content": "x" * 300_000}, user("hello")]]  # more than a pipe holds
    with ThreadPoolExecutor() as pool:
        first = pool.submit(ask, relay, games[0])
        until((tmp_path / "stuck.mark").exists)
        ask(relay, games[1])
        first.result()
    assert [seen(game)["history"] for game in games] == [[["user", "stuck"]], [["user", "hello"]]]


def test_a_slow_allowance_does_not_cost_the_open_threads(start, tmp_path, monkeypatch):
    relay, messages = start(), [user("hello")]
    ask(relay, messages)
    monkeypatch.setattr(codex_relay, "ANSWER", 0.8)
    monkeypatch.setattr(codex_relay, "FRESH", 0)
    (tmp_path / "slow").write_text("account/rateLimits/read")
    with pytest.raises(codex_relay.Lost, match="account/rateLimits/read: no answer"):
        relay.check()
    (tmp_path / "slow").write_text("")
    messages.append(user("more"))
    ask(relay, messages)
    assert opened(tmp_path) == ["new", "goes on"]


@pytest.mark.parametrize("step", ["account/rateLimits/read", "thread/start", "thread/inject_items", "turn/steer", "turn/start"])
def test_nothing_is_asked_of_the_model_after_the_client_has_left(start, tmp_path, monkeypatch, step):
    relay, messages = start(), [user("call build")]
    ask(relay, messages)
    messages += [result(messages[-1]["tool_calls"][0], "one"), user("silent")]
    if step != "turn/steer":
        messages[0] = user("shorter")  # so it takes a new thread
    monkeypatch.setattr(codex_relay, "FRESH", 0)
    (tmp_path / "slow").write_text(step)
    (tmp_path / "asked").unlink()
    with pytest.raises(Final, match="stopped waiting"):
        relay.complete({"model": "codex/m", "messages": messages, "tools": tools("build", "look")}, 0.6)
    until(lambda: step == "account/rateLimits/read" or "thread/unsubscribe" in (tmp_path / "asked").read_text())
    asked = (tmp_path / "asked").read_text().split()
    assert "result" not in asked
    assert ("thread/start" in asked) == (step in ("thread/start", "thread/inject_items", "turn/start"))
    assert ("turn/start" in asked) == (step == "turn/start")  # a turn that starts late is broken off
    assert ("turn/interrupt" in asked) == (step in ("turn/start", "turn/steer"))


def test_slow_steps_count_towards_the_time_the_client_waits(start, tmp_path, monkeypatch):
    relay, given, read = start(), [], codex_relay.Talk.read
    relay.codex()
    monkeypatch.setattr(codex_relay.Talk, "read", lambda talk, timeout: given.append(timeout) or read(talk, timeout))
    (tmp_path / "slow").write_text("thread/start")
    with pytest.raises(Final, match="stopped waiting"):
        relay.complete({"model": "codex/m", "messages": [user("silent")]}, 1.5)
    assert len(given) == 1 and given[0] <= 0.5


def test_no_new_try_after_the_client_has_left(start, tmp_path, monkeypatch):
    relay = start(pauses=(60,))
    monkeypatch.setattr(codex_relay, "FRESH", 0)
    with pytest.raises(Final, match="stopped waiting"):
        relay.complete({"model": "codex/m", "messages": [user("drop")]}, 1)
    assert (tmp_path / "asked").read_text().split().count("account/rateLimits/read") == 1


def test_a_switch_to_another_model_counts_for_the_whole_turn(start):
    relay = start()
    messages = [user("other call build")]
    assert ask(relay, messages)["model"] == "n"
    messages.append(result(messages[-1]["tool_calls"][0], "one"))
    assert ask(relay, messages)["model"] == "n"  # Codex says it once per turn
    messages.append(user("next turn"))
    assert ask(relay, messages)["model"] == "m"
    assert relay.counts["rerouted"] == 2


def test_a_broken_log_stops_the_start_but_not_a_reply(start, tmp_path, capsys):
    with pytest.raises(OSError):
        start(log=tmp_path / "missing" / "log.jsonl")
    relay = start()
    (tmp_path / "log.jsonl").unlink()
    (tmp_path / "log.jsonl").mkdir()
    assert ask(relay, [user("hello")])["choices"]
    assert "cannot write the log" in capsys.readouterr().err


def test_http_needs_the_token_and_answers_a_repeated_key_once(serve, tmp_path, monkeypatch):
    relay, url = serve(stop_at=50)

    def post(text="hello", token="test-token", key="k", data=None):
        body = data or json.dumps({"model": "codex/m", "messages": [user(text)]}).encode()
        return json.load(urlopen(Request(f"{url}/v1/chat/completions", data=body,
                                         headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key})))
    for bad, status in (({"token": "wrong"}, 401), ({"data": b"{}", "key": "x"}, 400), ({"data": b"{", "key": "y"}, 400)):
        with pytest.raises(HTTPError) as raised:
            post(**bad)
        assert raised.value.code == status
        assert json.load(raised.value)["error"]["message"]
    reply = post()
    assert post() == reply
    assert post(key="other")["id"] != reply["id"]
    assert post("something else")["id"] != reply["id"]
    assert relay.counts["replies"] == 3
    monkeypatch.setattr(codex_relay, "FRESH", 0)
    (tmp_path / "used").write_text("50")
    with pytest.raises(HTTPError):
        post(key="later")
    (tmp_path / "used").write_text("40")
    assert post(key="later")["choices"]  # a failure is not kept


def test_the_openai_client_gets_calls_errors_and_its_own_timeout(serve):
    openai = pytest.importorskip("openai")
    relay, url = serve()
    client = openai.OpenAI(base_url=url, api_key="test-token", max_retries=0, timeout=20)

    def create(text, **options):
        return client.chat.completions.create(model="codex/m", messages=[user(text)], tools=tools("build"), **options)
    reply = create("call build")
    assert reply.choices[0].message.tool_calls[0].function.name == "build"
    assert reply.usage.prompt_tokens_details.cached_tokens == 80
    with pytest.raises(openai.BadRequestError) as full:
        create("full")
    assert LLMOpponent._is_context_length_error(full.value)  # so the game's client drops old messages and tries again
    with pytest.raises(openai.APITimeoutError):
        create("silent", timeout=1)
    until(lambda: relay.counts["failures"] == 2)  # the relay stops too, long before its own 20 seconds
    assert relay.counts["replies"] == 1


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
