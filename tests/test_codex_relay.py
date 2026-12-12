"""Offline checks for relay prompt translation, CLI responses and HTTP request handling."""

import json
from contextlib import closing
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from threading import BoundedSemaphore

import pytest

from eval import codex_relay as relay
from eval.codex_relay import message, prompt


def test_wrapped_and_flat_tools_keep_order_and_compact_schema():
    tools = [
        {"function": {"name": "inspect", "description": "Look", "parameters": {"type": "object"}}},
        {"name": "wait"},
    ]
    assert prompt({"tools": tools}).endswith(
        '## Tools\n- inspect: Look parameters: {"type":"object"}\n'
        "- wait:  parameters: {}\n\n## Conversation\n"
    )


def test_multiple_calls_round_trip_with_results_in_reply_order():
    assistant = message([
        {"name": "inspect", "arguments": '{"x": 1}'},
        {"name": "wait", "arguments": ""},
    ])
    history = [
        {"role": "user", "content": "start"},
        assistant,
        {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
        {"role": "tool", "tool_call_id": "call_0", "content": "ready"},
    ]
    assert prompt({"messages": history}).endswith(
        "[user] start\n"
        '[assistant called] call_0: inspect({"x": 1}); call_1: wait({})\n'
        "[tool result call_1] ok\n[tool result call_0] ready"
    )


def test_no_calls_preserves_assistant_text():
    history = [message([]), {"role": "assistant", "tool_calls": [], "content": "done"}]
    assert prompt({"tools": None, "messages": history}).endswith(
        "[assistant] (no tool calls)\n[assistant] done"
    )


@pytest.mark.parametrize("version, config, expected", [
    (b"codex 1.0\n", b'model_reasoning_effort = "high"', ("codex 1.0", "high")),
    (b"\xff", b'model_reasoning_effort = "high"', (None, "high")),
    (b"codex 1.0\n", b"\xff", ("codex 1.0", None)),
])
def test_startup_metadata_decodes_sources_independently(monkeypatch, tmp_path, version, config, expected):
    monkeypatch.setenv("HOME", str(tmp_path))
    config_path = tmp_path / ".codex" / "config.toml"
    config_path.parent.mkdir()
    config_path.write_bytes(config)

    def fake_version(cmd, **kwargs):
        assert cmd == ["codex", "--version"]
        return CompletedProcess(cmd, 0, stdout=version.decode())

    monkeypatch.setattr(relay.subprocess, "run", fake_version)
    assert relay.codex_startup_metadata() == expected


@pytest.mark.parametrize("model, requested, served, reported", [
    ("codex/alias", "alias", "actual", "actual"),
    ("codex/alias", "alias", None, "alias"),
    ("codex", None, "default", "default"),
    ("codex", None, None, None),
])
def test_cli_model_attribution_and_usage(monkeypatch, recwarn, model, requested, served, reported):
    def fake_exec(cmd, **kwargs):
        if requested is None:
            assert "-m" not in cmd
        else:
            assert cmd[cmd.index("-m") + 1] == requested
        output = Path(cmd[cmd.index("-o") + 1])
        output.write_text(json.dumps({"calls": [{"name": "wait", "arguments": "{}"}]}))
        header = f"model: {served}\nreasoning effort: high\n" if served else ""
        usage = "tokens used\n12,345\n" if requested else ""
        return CompletedProcess(cmd, 0, stdout=usage, stderr=header)

    monkeypatch.setattr(relay.subprocess, "run", fake_exec)
    monkeypatch.setattr(relay, "CLI_VERSION", "codex 1.0")
    monkeypatch.setattr(relay, "CONFIG_REASONING", "medium")
    result = relay.run_codex({"model": model})
    assert not [w.message for w in recwarn if w.category is ResourceWarning and "out.json" in str(w.message)]

    assert result["model"] == reported
    assert result["codex"] == {
        "cli_version": "codex 1.0",
        "requested_model": requested,
        "requested_reasoning": None,
        "config_reasoning": "medium",
        "served_model": served,
        "served_reasoning": "high" if served else None,
    }
    assert result["provider"] == "codex-subscription"
    assert result["usage"] == {
        "cost": 0, "prompt_tokens": 12345 if requested else None, "completion_tokens": None,
    }
    calls = result["choices"][0]["message"]["tool_calls"]
    assert calls[0]["function"] == {"name": "wait", "arguments": "{}"}


def _post():
    class Handler(relay.Handler):
        token = "test-token"

    with (
        HTTPServer(("127.0.0.1", 0), Handler) as server,
        closing(HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as client,
    ):
        # Queue the small POST before serving it; no background thread or shutdown poll.
        client.request("POST", "/chat/completions", b"{}", {"Authorization": f"Bearer {Handler.token}"})
        server.handle_request()
        with client.getresponse() as response:
            assert response.getheader("Content-Type") == "application/json"
            return response.status, json.load(response)


@pytest.mark.parametrize("status", [401, 403, 429])
def test_upstream_status_and_message_survive_http(monkeypatch, status):
    detail = f"HTTP status {status}: upstream quota or credentials error"
    result = CompletedProcess(["codex"], 1, stdout="", stderr=detail)
    monkeypatch.setattr(relay.subprocess, "run", lambda *a, **kw: result)
    assert _post() == (status, {"error": detail})


@pytest.mark.parametrize("outcome", ["success", "timeout", "invalid-json", "missing-cli"])
def test_cli_releases_slot_and_workspace_before_reply(monkeypatch, outcome):
    gate = BoundedSemaphore(1)
    monkeypatch.setattr(relay.Handler, "gate", gate)
    reply = relay.Handler.reply
    workspace = None
    observations = []

    def observe(stage):
        # Probe without waiting for another request: even a leaked slot must not hang the test.
        available = gate.acquire(blocking=False)
        if available:
            gate.release()
        assert workspace is not None
        observations.append((stage, available, workspace.exists()))

    def fake_exec(cmd, **kwargs):
        nonlocal workspace
        workspace = Path(kwargs["cwd"])
        observe("exec")
        if outcome == "timeout":
            raise TimeoutExpired(cmd, kwargs["timeout"])
        if outcome == "missing-cli":
            raise FileNotFoundError("codex")
        output = Path(cmd[cmd.index("-o") + 1])
        output.write_text("{" if outcome == "invalid-json" else '{"calls": []}')
        return CompletedProcess(cmd, 0, stdout="", stderr="")

    def observed_reply(self, body, status):
        observe("reply")
        reply(self, body, status)

    monkeypatch.setattr(relay.subprocess, "run", fake_exec)
    monkeypatch.setattr(relay.Handler, "reply", observed_reply)
    status, body = _post()
    assert observations == [("exec", False, True), ("reply", True, False)]
    if outcome == "success":
        assert status == 200
        assert body["choices"][0]["message"] == message([])
    elif outcome == "timeout":
        assert (status, body) == (504, {"error": "codex timed out"})
    else:
        assert status == 502
        error_type = "JSONDecodeError" if outcome == "invalid-json" else "FileNotFoundError"
        assert body["error"].startswith(error_type + ":")


@pytest.mark.parametrize(
    "exit_code, stdout, stderr, expected",
    [
        pytest.param(0, "no response file", "", "no response file", id="missing-output"),
        pytest.param(1, "429 tokens used", "", "429 tokens used", id="not-an-http-status"),
        pytest.param(2, "ignored", "x" * 350 + "failed", "x" * 294 + "failed", id="stderr-tail"),
    ],
)
def test_local_cli_failures_are_bad_gateway(monkeypatch, exit_code, stdout, stderr, expected):
    result = CompletedProcess(["codex"], exit_code, stdout=stdout, stderr=stderr)
    monkeypatch.setattr(relay.subprocess, "run", lambda *a, **kw: result)
    assert _post() == (502, {"error": f"RuntimeError: codex exit {exit_code}: {expected}"})
