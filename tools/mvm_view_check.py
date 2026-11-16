"""Offline model-view regression checks; optionally audit existing R2 traces read-only.

Usage: python tools/mvm_view_check.py [R2_DIRECTORY]
"""
import json
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch
import io
import tempfile
import os

import mvm_llm_bot as bot


def compatibility_check():
    import subprocess
    import types

    def historical(revision):
        source = subprocess.check_output(["git", "show", f"{revision}:tools/mvm_llm_bot.py"],
                                         cwd=Path(__file__).resolve().parent.parent, text=True)
        module = types.ModuleType("historical_" + revision)
        module.__file__ = bot.__file__
        exec(compile(source, module.__file__, "exec"), module.__dict__)
        return module

    old, baseline = historical("0ad37ed"), historical("ea75b6c")
    state = {"tick": 800, "gold": 100, "population": 25, "housing": 30,
             "idle_peasants": 3, "rations": "normal", "ticks_per_month": 800,
             "stock": {"apples": 9, "bread": 8, "wood": 20},
             "units": [{"id": 1, "owner": 1, "type": "lord", "x": 1, "y": 2},
                       {"id": 2, "owner": 1, "type": "archer", "x": 3, "y": 4},
                       {"id": 3, "owner": 2, "type": "lord", "x": 5, "y": 6}],
             "buildings": [{"id": 8, "type": "keep", "x": 1, "y": 2}],
             "enemy": {"buildings": [{"id": 9, "type": "keep", "x": 5, "y": 6}]},
             "minimap": [[5, 6, 2]], "view": {"centre": [2, 3]}}

    class Game:
        def state(self):
            return state
        def _call(self, name, **kwargs):
            return [{"name": "end_turn", "description": "end turn",
                     "parameters": {"type": "object", "properties": {}}}] if name == "commands" else {}

    def messages(module, version):
        env = {} if version is None else {"MVM_LLM_VIEW": version}
        with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as tmp:
            os.environ["MVM_LLM_TRACE"] = str(Path(tmp) / "trace")
            model = module.LLMBot(1, "offline")
            model.system = "reference"
            seen = []
            def ask(messages):
                seen.append(messages[1]["content"])
                return {"role": "assistant", "tool_calls": [
                    {"id": "end", "function": {"name": "end_turn", "arguments": "{}"}}]}
            model.ask = ask
            state["gold"] = 100
            model.step(Game())
            state["gold"] = 135
            model.since = 200
            model.step(Game())
            return seen, model.model_settings().get("view_version")

    old_messages, _ = messages(old, None)
    base_messages, _ = messages(baseline, None)
    for version, expected in (("1", old_messages), ("2", base_messages), (None, base_messages)):
        actual, recorded = messages(bot, version)
        assert len(actual) == 2 and actual == expected
        assert recorded == (version or "2")
    with patch.dict(os.environ, {"MVM_LLM_VIEW": "invalid"}):
        try:
            bot.LLMBot(1, "offline")
        except ValueError:
            pass
        else:
            raise AssertionError("invalid view accepted")
    print("MVM-VIEW-COMPAT PASS")


def check():
    compatibility_check()
    # Extract the actual reader schema without importing its platform-specific runtime.
    import ast
    source = ast.parse((Path(__file__).resolve().parent.parent / "bridge" / "real_game.py").read_text())
    goods = next(ast.literal_eval(node.value) for node in source.body
                 if isinstance(node, ast.Assign) and any(
                     isinstance(target, ast.Name) and target.id == "GOODS" for target in node.targets))
    state = {"stock": {good: 0 for good in goods}, "units": [], "buildings": []}
    assert bot.summary(state, 1)["stock"] == state["stock"]
    print("zero goods shown")
    for name in ("state", "events"):
        value = {"payload": '\\"é' * 8000}
        content = bot.tool_content(value, name)
        assert len(content) <= bot.STATE_EVENTS_CAP and json.loads(content)["truncated"] is True
        assert "state" in json.loads(content)["guidance"]
        small = {"payload": "x" * 100}
        assert json.loads(bot.tool_content(small, name)) == small
        whole = {"payload": "x" * 20000}
        assert json.loads(bot.tool_content(whole, name)) == whole and "truncated" not in json.loads(bot.tool_content(whole, name))
        print(f"{name} whole")
        print(f"{name} bounded")
    assert json.loads(bot.tool_content({"payload": "x" * 20000}, "look"))["truncated"]
    class Game:
        def state(self):
            return state
        def _call(self, name, **kwargs):
            if name == "commands":
                return [{"name": n, "description": n, "parameters": {"type": "object", "properties": {}}}
                        for n in ("state", "events", "end_turn")]
            return {"payload": name * 12000}
    model = bot.LLMBot(1, "offline")
    model.system = "offline reference"
    seen = []
    def ask(messages):
        seen.append(json.loads(json.dumps(messages)))
        if len(seen) == 1:
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": name, "function": {"name": name, "arguments": "{}"}}
                for name in ("state", "events")]}
        return {"role": "assistant", "content": None, "tool_calls": [
            {"id": "end", "function": {"name": "end_turn", "arguments": "{}"}}]}
    model.ask = ask
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"MVM_LLM_TRACE": str(Path(d) / "trace")}):
        model.step(Game())
        trace = json.loads(Path(os.environ["MVM_LLM_TRACE"]).read_text())
        sizes = {entry["name"]: entry for entry in trace["tool_sizes"]}
        for name in ("state", "events"):
            assert sizes[name]["original_chars"] == len(json.dumps({"payload": name * 12000}))
            assert sizes[name]["sent_chars"] <= bot.STATE_EVENTS_CAP
    assert json.loads(seen[0][1]["content"])["state"]["stock"] == state["stock"]
    assert model.model_settings()["view_version"] == "2"
    state.update(gold=100, population=25, housing=30, idle_peasants=4,
                 rations="normal", ticks_per_month=800)
    state["stock"].update(apples=4, cheese=3, meat=2, bread=1, wheat=100)
    model.since = 200
    model.ask = lambda messages: {"role": "assistant", "tool_calls": [
        {"id": "end", "function": {"name": "end_turn", "arguments": "{}"}}]}
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"MVM_LLM_TRACE": str(Path(d) / "trace")}):
        model.step(Game())
        state["gold"] = 135
        state["rations"] = 0
        model.since = 200
        model.step(Game())
        turns = [json.loads(line)["saw"]["state"]["economy"]
                 for line in Path(os.environ["MVM_LLM_TRACE"]).read_text().splitlines()]
    assert turns[0] == {"gold_change_since_last_turn": None, "food_months_left": 2.5,
                        "population": 25, "housing": 30, "idle_peasants": 4}
    assert turns[1]["gold_change_since_last_turn"] == 35 and turns[1]["food_months_left"] is None
    state["rations"] = 2
    assert bot.summary(state, 1)["economy"]["food_months_left"] == 2.5
    state["population"] = 0
    assert bot.summary(state, 1)["economy"]["food_months_left"] is None
    print("economy turn view and version verified")
    for message in seen[1][-2:]:
        name = message["tool_call_id"]
        assert len(message["content"]) <= bot.STATE_EVENTS_CAP
        assert json.loads(message["content"])["truncated"] is True
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
        "MVM_LLM_USAGE": str(Path(d) / "usage"), "MVM_LLM_BUDGET_USD": "1",
        "OPENROUTER_API_KEY": "offline-test"}):
        bot._spent = None
        model = bot.LLMBot(1, "offline")
        model.tools = []
        response = {"usage": {"cost": 0.01}, "choices": [
            {"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None}}]}
        def open_request(request, timeout):
            payload = json.loads(request.data)
            assert payload["max_tokens"] == 16000
            return io.BytesIO(json.dumps(response).encode())
        with patch("urllib.request.urlopen", side_effect=open_request):
            model.ask([])
        record = json.loads(Path(os.environ["MVM_LLM_USAGE"]).read_text())
        assert record["max_tokens"] == 16000 and record["finish_reason"] == "tool_calls"
        assert model.finish_reasons == ["tool_calls"]
        print("max_tokens=16000")
        bot._spent = None


def audit(root):
    counts, truncated, maximum = Counter(), Counter(), Counter()
    paths = sorted(Path(root).rglob("trace.jsonl"))
    if not paths:
        raise ValueError("no trace.jsonl files found")
    for path in paths:
        with path.open() as source:
            for line in source:
                row = json.loads(line)
                calls = {}
                for message in row["exchange"]:
                    if message.get("role") == "assistant":
                        calls.update({c["id"]: c["function"]["name"]
                                      for c in message.get("tool_calls") or []})
                    elif message.get("role") == "tool":
                        name = calls[message["tool_call_id"]]
                        content = message["content"]
                        value = json.loads(content)
                        counts[name] += 1
                        maximum[name] = max(maximum[name], len(content))
                        if isinstance(value, dict) and value.get("truncated") is True:
                            truncated[name] += 1
                        elif name in ("state", "events"):
                            assert json.loads(bot.tool_content(value, name)) == value
    assert sum(counts.values()) > 6000
    print(f"Recorded tool messages: {sum(counts.values())}; files: {len(paths)}")
    for name in ("state", "events"):
        print(f"{name}: {counts[name]} messages, max visible {maximum[name]} chars, "
              f"already truncated {truncated[name]}")
    print("Recorded state/events were capped at 6000 chars; they cannot supply full >6000-character examples or establish original maxima.")


if __name__ == "__main__":
    check()
    if len(sys.argv) > 1:
        audit(sys.argv[1])
    print("MVM-VIEW PASS")
