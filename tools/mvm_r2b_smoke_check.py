"""Inspect saved R2b smoke evidence, or run synthetic checks with no arguments."""
import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


def read_jsonl(path):
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{path}: missing or invalid records")
    return rows


def inspect(directory):
    directory = Path(directory)
    results = read_jsonl(directory / "results.jsonl")
    traces = read_jsonl(directory / "trace.jsonl")
    seats = set()
    versions = set()
    references = []
    for result in results:
        match = result.get("match_id")
        if not isinstance(match, str) or not match or result.get("error") or not result.get("reason"):
            raise ValueError("missing or unsuccessful result")
        for player in (1, 2):
            policy = result.get(f"p{player}")
            if not isinstance(policy, str) or not policy:
                raise ValueError(f"{match}: missing player policy")
            if policy.startswith("llm:"):
                key = (match, player, policy[4:])
                if key in seats:
                    raise ValueError(f"duplicate model seat: {key}")
                seats.add(key)
                settings = result.get("model_settings", {}).get(str(player), {})
                version, sha = settings.get("reference_version"), settings.get("reference_sha256")
                if (settings.get("model") != policy[4:] or not isinstance(sha, str) or len(sha) != 64
                        or any(c not in "0123456789abcdef" for c in sha) or version != sha[:12]):
                    raise ValueError(f"{key}: missing or invalid model reference")
                versions.add(version)
                references.append({"match_id": match, "player": player, "model": policy[4:], "reference_version": version})
    if not seats:
        raise ValueError("no model seats")
    counts = Counter()
    trace_requests = Counter()
    seen_turns = set()
    max_chars = {"state": None, "events": None}
    unknown_sizes = set()
    for tr in traces:
        key = (tr.get("match_id"), tr.get("player"), tr.get("model"))
        turn = tr.get("turn")
        if key not in seats or type(turn) is not int or (key, turn) in seen_turns:
            raise ValueError(f"unexpected or duplicate trace: {key} turn {turn}")
        seen_turns.add((key, turn))
        state = tr.get("saw", {}).get("state")
        if not isinstance(state, dict) or not isinstance(state.get("stock"), dict):
            raise ValueError(f"{key}: missing model-visible state stock")
        counts["states"] += 1
        counts["zero_goods"] += sum(type(v) in (int, float) and v == 0 for v in state["stock"].values())
        exchange = tr.get("exchange")
        if not isinstance(exchange, list):
            raise ValueError(f"{key}: missing exchange")
        reasons = tr.get("finish_reasons")
        assistants = [message for message in exchange if isinstance(message, dict) and message.get("role") == "assistant"]
        if not isinstance(reasons, list) or len(reasons) != len(assistants):
            raise ValueError(f"{key}: missing or misaligned finish_reasons")
        reason_iter = iter(reasons)
        pending = {}
        sizes = tr.get("tool_sizes")
        if sizes is not None and not isinstance(sizes, list):
            raise ValueError(f"{key}: invalid tool_sizes")
        size_by_id = {}
        for size in sizes or []:
            if not isinstance(size, dict) or not isinstance(size.get("tool_call_id"), str) or size["tool_call_id"] in size_by_id:
                raise ValueError(f"{key}: invalid or duplicate tool size")
            size_by_id[size["tool_call_id"]] = size
        seen_sizes = set()
        for message in exchange:
            if not isinstance(message, dict):
                raise ValueError(f"{key}: invalid message")
            if message.get("role") == "tool":
                call_id = message.get("tool_call_id")
                if call_id not in pending:
                    raise ValueError(f"{key}: unmatched tool result")
                name = pending.pop(call_id)
                content = message.get("content")
                if not isinstance(content, str):
                    raise ValueError(f"{key}: invalid tool content")
                try:
                    payload = json.loads(content)
                except ValueError as exc:
                    raise ValueError(f"{key}: invalid tool content JSON") from exc
                original = None
                if sizes is not None:
                    size = size_by_id.get(call_id)
                    if (size is None or size.get("name") != name or size.get("sent_chars") != len(content)
                            or type(size.get("original_chars")) is not int or size["original_chars"] < 0):
                        raise ValueError(f"{key}: misaligned tool size")
                    original = size["original_chars"]
                    seen_sizes.add(call_id)
                if name in max_chars:
                    cut = isinstance(payload, dict) and payload.get("truncated") is True
                    counts[name + "_cuts"] += cut
                    # Without metadata, only an uncut message reveals the original size.
                    if original is None and not cut:
                        original = len(content)
                    elif original is None:
                        unknown_sizes.add(name)
                    if original is not None:
                        max_chars[name] = max(max_chars[name] or 0, original)
                continue
            if message.get("role") != "assistant":
                continue
            finish = next(reason_iter)
            if not isinstance(finish, str) or not finish:
                raise ValueError(f"{key}: missing finish_reason")
            counts["replies"] += 1
            counts["length_finishes"] += finish == "length"
            truncated = finish == "length"
            trace_requests[(key, turn)] += 1
            calls = message.get("tool_calls", []) or []
            if not isinstance(calls, list):
                raise ValueError(f"{key}: invalid tool_calls")
            for call in calls:
                try:
                    call_id, name = call["id"], call["function"]["name"]
                    if not isinstance(call_id, str) or not isinstance(name, str) or call_id in pending:
                        raise ValueError(f"{key}: invalid or duplicate tool call")
                    pending[call_id] = name
                except (KeyError, TypeError) as exc:
                    raise ValueError(f"{key}: invalid tool call") from exc
                try:
                    args = call["function"]["arguments"]
                    parsed = json.loads(args)
                    if not isinstance(parsed, dict):
                        raise ValueError("not an object")
                except (KeyError, TypeError, ValueError):
                    counts["invalid_tool_json"] += 1
                    truncated = True
            counts["truncated"] += truncated
        if pending or (sizes is not None and seen_sizes != set(size_by_id)):
            raise ValueError(f"{key}: unaligned tool calls or sizes")
    if {k for k, _ in trace_requests} != seats:
        raise ValueError("one or more model seats lack request evidence")
    report = {"models": sorted({seat[2] for seat in seats}), "model_count": len({seat[2] for seat in seats}),
              "reference_versions": sorted(versions), "references": references, **{k: counts[k] for k in
              ("states", "replies", "length_finishes", "invalid_tool_json", "zero_goods", "truncated",
               "state_cuts", "events_cuts")},
              "tool_cut": counts["state_cuts"] + counts["events_cuts"],
              "max_state_chars": None if "state" in unknown_sizes else max_chars["state"],
              "max_events_chars": None if "events" in unknown_sizes else max_chars["events"]}
    return report


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        result = {"match_id": "test", "p1": "llm:model-a", "p2": "rush", "reason": "tick cap",
                  "model_settings": {"1": {"model": "model-a", "reference_sha256": "a" * 64,
                                           "reference_version": "a" * 12}}}
        trace = {"match_id": "test", "player": 1, "model": "model-a", "turn": 0,
                 "saw": {"state": {"stock": {"wood": 0}}},
                 "finish_reasons": ["tool_calls"],
                 "exchange": [{"role": "assistant",
                               "tool_calls": [{"id": "s", "function": {"name": "state", "arguments": "{}"}},
                                              {"id": "e", "function": {"name": "events", "arguments": "{}"}}]},
                              {"role": "tool", "tool_call_id": "s", "content": json.dumps({"truncated": True, "preview": "old"})},
                              {"role": "tool", "tool_call_id": "e", "content": json.dumps({"events": []})}]}
        def save(name, value):
            (root / name).write_text(json.dumps(value) + "\n")
        save("results.jsonl", result); save("trace.jsonl", trace)
        report = inspect(root)
        assert report["model_count"] == 1 and report["zero_goods"] > 0
        assert report["state_cuts"] == 1 and report["events_cuts"] == 0
        assert report["max_state_chars"] is None and report["max_events_chars"] == len(trace["exchange"][2]["content"])
        trace["tool_sizes"] = [
            {"tool_call_id": "s", "name": "state", "original_chars": 45000, "sent_chars": len(trace["exchange"][1]["content"])},
            {"tool_call_id": "e", "name": "events", "original_chars": len(trace["exchange"][2]["content"]), "sent_chars": len(trace["exchange"][2]["content"])}]
        save("trace.jsonl", trace)
        assert inspect(root)["max_state_chars"] == 45000
        trace["tool_sizes"][0]["sent_chars"] += 1
        save("trace.jsonl", trace)
        try:
            inspect(root)
        except ValueError:
            pass
        else:
            raise AssertionError("misaligned size accepted")
        trace["tool_sizes"][0]["sent_chars"] -= 1
        save("trace.jsonl", trace)
        command = [sys.executable, __file__, str(root)]
        passed = subprocess.run(command, capture_output=True, text=True)
        assert passed.returncode == 0 and passed.stdout.strip() == (
            "SMOKE OK models=1 truncated=0 zero_stocks=True ref=" + "a" * 12 +
            f" max_state_chars=45000 max_events_chars={len(trace['exchange'][2]['content'])} state_cuts=1 events_cuts=0 tool_cut=1")
        msg = trace["exchange"][0]
        trace["finish_reasons"][0] = "length"; msg["tool_calls"][0]["function"]["arguments"] = "{"
        trace["saw"]["state"]["stock"]["wood"] = 0
        save("trace.jsonl", trace)
        report = inspect(root)
        assert all(report[k] == 1 for k in ("length_finishes", "invalid_tool_json", "zero_goods", "truncated"))
        failed = subprocess.run(command, capture_output=True, text=True)
        assert failed.returncode == 1 and failed.stderr.startswith("SMOKE FAIL")
        del trace["finish_reasons"]; save("trace.jsonl", trace)
        try:
            inspect(root)
        except ValueError:
            pass
        else:
            raise AssertionError("missing finish reason accepted")
    print("MVM-R2B-SMOKE SELF-TEST PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", nargs="?")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test or not args.run_dir:
        if args.self_test and args.run_dir:
            parser.error("--self-test cannot be combined with run_dir")
        self_test()
        return
    try:
        report = inspect(args.run_dir)
        if report["truncated"] or not report["zero_goods"]:
            raise ValueError("truncated replies or no zero stock visible")
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"SMOKE FAIL: {exc}\n")
    refs = ",".join(report["reference_versions"])
    print(f"SMOKE OK models={report['model_count']} truncated={report['truncated']} zero_stocks=True ref={refs} "
          f"max_state_chars={report['max_state_chars']} max_events_chars={report['max_events_chars']} "
          f"state_cuts={report['state_cuts']} events_cuts={report['events_cuts']} tool_cut={report['tool_cut']}")


if __name__ == "__main__":
    main()
