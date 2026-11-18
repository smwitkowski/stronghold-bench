"""Synthetic, offline checks for the probe reporter."""
import contextlib
import gzip
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

import mvm_probe_report as probe
from mvm_llm_bot import LLMBot, scenario_reference


def call(cid, name, arguments):
    return {"id": cid, "function": {"name": name, "arguments": json.dumps(arguments)}}


def main():
    assert probe.refusal_reason("tile (1,2) is not free") == "not free (no reason)"
    assert probe.refusal_reason("tile (3,4) is not free") == "not free (no reason)"
    assert probe.refusal_reason("tile (1,2) is not free: own wall; nothing was placed") == "own wall"
    assert probe.refusal_reason("tile (3,4) is not free: own wall; nothing was placed") == "own wall"
    assert probe.refusal_reason("tile (3,4) is taken by a queued wall; nothing was placed") == "taken by a queued wall"
    calls = [call("a", "build_wall", {"kind": "stairs"}), call("b", "build", {"building": "gatehouse"}),
             call("c", "dig_moat", {}), call("d", "look", {}), call("e", "build_wall", {"kind": "crenels"})]
    exchange = [{"role": "assistant", "tool_calls": calls}]
    exchange += [{"role": "tool", "tool_call_id": ident, "content": json.dumps(content)} for ident, content in
                 [("a", {"queued": True}), ("b", {"error": "no stone"}), ("c", {"queued": True}),
                  ("d", {}), ("e", {"queued": True})]]
    trace = [{"match_id": "game", "player": 1, "turn": 0, "exchange": exchange},
             {"match_id": "game", "player": 1, "turn": 1, "saw": {"last_turn_results": [
                 'build_wall {}: ok', 'dig_moat {}: refused: blocked', 'build_wall {}: ok']}, "exchange": []}]
    orders, reads = probe.analyse(trace)
    assert [o["status"] for o in orders] == ["executed ok", "refused at submission", "accepted but not executed", "executed ok"]
    assert orders[1]["detail"] == "no stone" and orders[2]["detail"] == "blocked" and reads["look"] == 1
    row = {"match_id": "game", "p1": "llm:test", "p2": "nop", "ticks": 4800, "winner": None}
    with tempfile.TemporaryDirectory() as tmp:
        tel = {"buildings": [[0, [[1, "keep", 1, 2, 2, [[2, 2, 3]]]]]],
               "terrain_layers": [[0, ["....."] * 5]],
               "economy": [[0, {"1": {"population": 0, "gold": 0}}]]}
        with gzip.open(Path(tmp) / "game.telemetry.json.gz", "wt") as out:
            json.dump(tel, out)
        with contextlib.redirect_stdout(io.StringIO()):
            games = probe.report([row], trace, tmp)
            assert games[0]["enclosed"] is False and games[0]["wall_tiles"] == 0
            assert games[0]["refusal_reasons"] == {"blocked": 1}
            digest = hashlib.sha256(scenario_reference("mvm-wall-probe-v1").encode()).hexdigest()
            usage = [{"match_id": "game", "player": 1, "reference_sha256": digest}]
            assert not probe.smoke([row], trace, [])
            assert probe.smoke([row], trace, usage)
            from unittest.mock import patch
            with patch("mvm_llm_bot.scenario_reference", return_value=scenario_reference("mvm-wall-probe-v1")) as render:
                assert probe.smoke([row], trace, usage, "mvm-wall-probe-v2")
                render.assert_called_with("mvm-wall-probe-v2")
            assert not probe.smoke([row], trace, [dict(usage[0], reference_sha256="wrong")])
            assert not probe.smoke([row], trace, usage + [dict(usage[0], match_id="other", reference_sha256="wrong")])
            assert not probe.smoke([dict(row, ticks=4799)], trace, usage)
    one = [{"turn": 0, "saw": {"state": {"tick": 0}}, "exchange": [
                {"role": "assistant", "tool_calls": [call("a", "build_wall", {})]},
                {"role": "tool", "tool_call_id": "a", "content": "{}"}]},
           {"turn": 1, "saw": {"state": {"tick": 200}, "last_turn_results": ["build_wall {}: ok"]}, "exchange": []}]
    tel = {"terrain_layers": [[0, ["....."] * 5]], "economy": [[0, {}], [200, {}]]}
    assert probe.analyse(one, tel, 1)[0][0]["status"] == "executed; no new wall tiles observed"
    tel["economy"].pop()
    assert probe.analyse(one, tel, 1)[0][0]["status"] == "executed ok"
    assert probe.analyse(one[:1], tel, 1)[0][0]["status"] == "unresolved (last turn)"
    class Fake:
        def state(self):
            return {}
        def _call(self, name, **args):
            if name == "commands":
                return [{"name": n, "description": n, "parameters": {"type": "object", "properties": {}}}
                        for n in ("build_wall", "end_turn")]
            return {"queued": True}

    with tempfile.TemporaryDirectory() as tmp:
        old = os.environ.get("MVM_LLM_TRACE")
        os.environ["MVM_LLM_TRACE"] = str(Path(tmp) / "trace.jsonl")
        try:
            for scenario in ("mvm-wall-probe-v1", "mvm-ltn-std-v1"):
                bot = LLMBot(1, "test")
                bot.match_id = scenario
                bot.set_scenario(scenario)
                replies = iter([{"role": "assistant", "tool_calls": [
                    call("wall", "build_wall", {"kind": "wall"}), call("end", "end_turn", {})]}])
                bot.ask = lambda messages: next(replies)
                bot.step(Fake())
                bot.resolved({"results": [{"ok": True, "result": {"tiles": 0}}], "ticks_run": 200})
            recorded = probe.lines(os.environ["MVM_LLM_TRACE"])
            assert len(recorded) == 2
            assert all("system" not in row and "kind" not in row for row in recorded)
            assert all(probe.analyse([row])[0][0]["status"] == "unresolved (last turn)" for row in recorded)
        finally:
            if old is None:
                del os.environ["MVM_LLM_TRACE"]
            else:
                os.environ["MVM_LLM_TRACE"] = old
    print("mvm-probe-report PASS")


if __name__ == "__main__":
    main()
