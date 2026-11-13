"""Offline regression checks for signed replay comparison and replay output."""
import contextlib
import copy
import hashlib
import hmac
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

import mvm_league
import mvm_replay

KEY = b"offline-replay-key"


def signed(records):
    entries, previous = [], ""
    for seq, record in enumerate(records):
        entry = dict(copy.deepcopy(record), seq=seq, prev=previous)
        entry["mac"] = hmac.new(KEY, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        previous = entry["mac"]
        entries.append(entry)
    return entries


def records():
    return [
        {"kind": "command", "slice": 0, "player": 1, "cmd": "move",
         "args": {"x": 4}, "result": {"ok": False, "error": "blocked"}, "queue_order": 0},
        {"kind": "slice", "slice": 0, "fingerprint": "state-1", "ticks_run": 10,
         "match_over": {"winner": 1}},
    ]


def rejected(left, right, tolerant):
    try:
        mvm_replay.compare(signed(left), signed(right), KEY, refusal_wording=tolerant)
    except ValueError:
        return
    raise AssertionError(f"comparison unexpectedly accepted (tolerant={tolerant})")


def test_identical():
    log = signed(records())
    assert mvm_replay.compare(log, log, KEY) is True
    assert mvm_replay.compare(log, log, KEY, refusal_wording=True) == []


def test_refusal_wording():
    left, right = records(), records()
    right[0]["result"]["error"] = "path blocked"
    rejected(left, right, False)
    assert mvm_replay.compare(signed(left), signed(right), KEY, refusal_wording=True) == [
        (0, 1, "move", "blocked", "path blocked")]


def test_semantic_differences():
    left = records()
    variants = []
    right = records(); right[0]["result"] = {"ok": True}; variants.append(("accepted_vs_refused", right))
    right = records(); right[0]["args"]["x"] = 5; variants.append(("args", right))
    right = records(); right[0]["result"]["extra"] = 1; variants.append(("extra_result_key", right))
    right = records(); right.pop(0); variants.append(("missing_command", right))
    right = records(); right.insert(1, copy.deepcopy(right[0])); variants.append(("extra_command", right))
    right = records(); right[1]["fingerprint"] = "state-2"; variants.append(("fingerprint", right))
    for name, right in variants:
        for tolerant in (False, True):
            try:
                rejected(left, right, tolerant)
            except AssertionError as exc:
                raise AssertionError(name) from exc


def test_cli_output():
    row = {"unit_id": "pair", "match_id": "match", "scenario": "offline", "seed": 1,
           "p2": "bot", "winner": 1, "image": "recorded",
           "replay_env": {"BENCH_DRAW_EVERY": None, "BENCH_NO_CHARGE": None}}
    args = SimpleNamespace(pair="pair", run="run", match=None, film=None, telemetry=None,
                           allow_refusal_wording=False, image="override")
    original = signed(records())
    started_envs = []
    class Launcher:
        def __init__(self, name):
            pass
        def start(self, scenario, seed, key, env):
            started_envs.append(env)
            return "url", {}, "handle"
        def log(self, handle):
            return replayed
        def stop(self, handle):
            pass
    def read(path):
        return [row] if path.name == "results.jsonl" else original
    for tolerant, changed in ((False, False), (True, False), (True, True)):
        args.allow_refusal_wording = tolerant
        replay_records = records()
        if changed:
            replay_records[0]["result"]["error"] = "x" * 250
        replayed = signed(replay_records)
        output = io.StringIO()
        with patch.object(mvm_league, "run_dir", return_value=__import__("pathlib").Path("/offline")), \
             patch.object(mvm_league, "get_key", return_value=KEY.decode()), \
             patch.object(mvm_league, "read_jsonl", side_effect=read), \
             patch.object(mvm_league, "DockerLauncher", Launcher), \
             patch.object(mvm_league, "_players", return_value={}), \
             patch.object(mvm_replay, "replay"), contextlib.redirect_stdout(output):
            mvm_league.cmd_replay(args)
        expected = "REPLAY-SAME match winner=1\n"
        if changed:
            expected = ("REPLAY-SAME-EXCEPT-WORDING match winner=1 refusals=1\n"
                        + "WORDING slice=0 player=1 cmd=move orig=blocked repl=" + "x" * 200 + "\n")
        assert output.getvalue() == expected, repr(output.getvalue())
        assert started_envs[-1]["BENCH_IMAGE"] == "override"


if __name__ == "__main__":
    for test in (test_identical, test_refusal_wording, test_semantic_differences, test_cli_output):
        test()
        print(f"PASS {test.__name__}")
