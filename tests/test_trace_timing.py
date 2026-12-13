import json
from datetime import datetime, timedelta, timezone

import pytest

from eval.trace_timing import analyze, read_rows


def row(player=1, number=1, start=0, elapsed=1000, tool_ms=None, name="find_sites"):
    ts = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=start)
    record = dict(match_id="private", player=player, turn=1, round=number, ts=ts.isoformat(),
                  elapsed_ms=elapsed, tool_calls=[], tool_results=[], timing_spans=[
                      dict(phase="model", offset_ms=0, duration_ms=elapsed)])
    if tool_ms is not None:
        record["tool_calls"].append({"function": {"name": name, "arguments": "private"}})
        record["tool_results"].append({"result": {"hidden": "private"}})
        record["timing_spans"].append(dict(phase="tool", call_index=0, offset_ms=elapsed, duration_ms=tool_ms))
    return record


def test_concurrent_seats_distinguish_wall_time_from_seat_time():
    # P1 request [0,1], tool [1,13], gap [1,14]. P2 request [0,3], tool [3,14], gap [3,15].
    rows = [row(tool_ms=12000), row(2, elapsed=3000, tool_ms=11000, name="look"),
            row(1, 2, 14000), row(2, 2, 15000)]
    result = analyze(reversed(rows))
    assert result["coverage"]["long_gaps_with_peer_long_gap"] == 2
    assert result["tools"]["find_sites"] == {"calls": 1, "ms": 12000}
    assert result["batches"]["find_sites"]["long_gaps"] == 1
    assert result["batches"]["other"]["long_gaps"] == 1
    windows = result["windows_ms"]
    assert windows["tool_seat"] == 23000
    assert windows["tool_simultaneous"] == 10000
    assert windows["tool_union"] == 13000
    assert windows["tool_peer_model"] == 2000
    assert windows["long_gap_seat"] == 25000
    assert windows["long_gap_union"] == 14000
    assert windows["long_gap_peer_gap"] == 22000
    assert windows["long_gap_peer_request"] == 3000
    assert "private" not in json.dumps(result)


def test_missing_rounds_duplicates_and_separate_matches_do_not_create_gaps():
    first = row(tool_ms=300)
    rows = [first, first, row(number=3, start=30000), dict(row(2), match_id="other"),
            dict(row(2), turn=2), dict(row(), turn=2, ts=None)]
    out = analyze(rows)
    assert out["coverage"]["missing_rounds"] == 1
    assert out["coverage"]["duplicate_rounds"] == 1
    assert out["coverage"]["missing_timestamp"] == 1
    assert out["spans"]["model_count"] == 5
    assert out["windows_ms"]["model_union"] == 4000
    assert "gaps" not in out["coverage"]


def test_legacy_torn_and_unkeyed_rows(tmp_path):
    first = row()
    del first["timing_spans"]
    path = tmp_path / "sample.jsonl"
    path.write_bytes(b"\xff\n" + json.dumps(first).encode() + b"\nnull\n" +
                     json.dumps(row(number=2, start=11000)).encode() + b'\n{"turn":')
    out = analyze(read_rows([path]))
    assert out["coverage"]["invalid_rows"] == 3
    assert out["coverage"]["missing_spans"] == 1
    assert out["coverage"]["gaps"] == 1
    assert "long_gaps" not in out["coverage"]  # exactly 10 seconds
    assert out["windows_ms"]["gap_union"] == 10000
    orphan = analyze([dict(row(tool_ms=30), match_id=None, ts="2026-01-01")])
    assert orphan["coverage"]["unkeyed_rows"] == 1
    assert orphan["tools"]["find_sites"]["ms"] == 30
    assert orphan["windows_ms"] == {}


def test_partial_dispatch_uses_index_not_result_or_call_id():
    partial = row(tool_ms=12000)
    partial["tool_calls"].insert(0, {"function": {"name": "note"}})
    partial["timing_spans"][1]["call_index"] = 1
    out = analyze([partial])
    assert out["coverage"]["partial_results"] == 1
    assert out["tools"] == {"find_sites": {"calls": 1, "ms": 12000, "missing_results": 1}}
    assert out["windows_ms"]["tool_union"] == 12000
    assert "gap_union" not in out["windows_ms"]


@pytest.mark.parametrize("bad", [None, [], {"phase": []}, {"phase": "model", "duration_ms": -1, "offset_ms": 1},
                                  {"phase": "tool", "call_index": True, "duration_ms": 1, "offset_ms": 1000}])
def test_bad_spans_and_unknown_names_never_echo_input(bad):
    record = row(tool_ms=10, name="private")
    record["timing_spans"].append(bad)
    out = analyze([record])
    assert out["coverage"]["invalid_spans"] == 1
    assert out["tools"] == {"unknown": {"calls": 1, "ms": 10}}
    assert "private" not in json.dumps(out)


def test_impossible_clock_order_and_overlap_are_reported():
    first = row(tool_ms=500)
    first["timing_spans"].append(first["timing_spans"][-1])
    out = analyze([first, row(number=2, start=500)])
    assert out["coverage"]["invalid_spans"] == 1
    assert out["coverage"]["clock_conflicts"] == 1
    assert out["coverage"]["span_clock_conflicts"] == 2
    assert out["spans"]["tool_ms"] == 500
    assert "tool_union" not in out["windows_ms"]


def test_compare_only_batches_from_same_seat_turn_and_keep_unknown_durations_absent():
    site = row(tool_ms=12000)
    look = row(number=2, start=13250, tool_ms=500, name="look")
    final = row(number=3, start=15000)
    legacy = dict(row(2, tool_ms=10, name="look"), timing_spans=None)
    out = analyze([site, look, final, legacy, row(2, 2, 22000)])
    assert out["coverage"]["mixed_seat_turns"] == 1
    assert out["batches"]["mixed_find_sites"] == {
        "gaps": 1, "gap_ms": 12250, "long_gaps": 1, "gaps_with_tool_spans": 1, "observed_tool_ms": 12000}
    assert out["batches"]["mixed_other"]["gap_ms"] == 750
    assert out["batches"]["other"]["gaps"] == 2
    assert out["batches"]["other"]["gaps_with_tool_spans"] == 1
    assert "observed_tool_ms" not in analyze([legacy, row(2, 2, 22000)])["batches"]["other"]


def test_missing_elapsed_retains_only_measured_spans_and_no_inferred_gap():
    out = analyze([dict(row(tool_ms=100), elapsed_ms=None), row(number=2, start=15000)])
    assert out["coverage"]["missing_elapsed"] == 1
    assert out["windows_ms"]["tool_union"] == 100
    assert "gap_union" not in out["windows_ms"]


def test_touching_long_gaps_stay_distinct_across_zero_ms_request():
    out = analyze([row(), row(number=2, start=12000, elapsed=0), row(number=3, start=23000),
                   row(2), row(2, 2, 23000)])
    assert out["coverage"]["long_gaps"] == out["coverage"]["long_gaps_with_peer_long_gap"] == 3
    assert out["windows_ms"]["long_gap_union"] == 22000


def test_partial_span_list_distinguishes_missing_rpc_from_parse_and_local_results():
    record = row(tool_ms=100)
    record["timing_spans"].pop()
    for name, result in [("look", {"stage": "parse"}), ("note", {}), ("end_turn", {})]:
        record["tool_calls"].append({"function": {"name": name}})
        record["tool_results"].append({"result": result})
    out = analyze([record])
    assert out["coverage"]["rpc_results_without_spans"] == 1
    assert out["tools"] == {}


def site_call(building, returned, **args):
    call = {"id": "site", "function": {"name": "find_sites", "arguments": json.dumps(
        {"building": building, **args})}}
    reply = {"error": "private"} if returned is None else {
        "result": [{"x": 100 + 4 * i, "y": 120} for i in range(returned)]}
    return call, {"tool_call_id": "site", "result": reply}


def test_distinguish_short_site_batch_and_overlapping_peer_gap():
    search = row()
    call, reply = site_call("quarry", 3)
    search.update(tool_calls=[call], tool_results=[reply])
    peer = row(2, tool_ms=11000, name="look")
    out = analyze([search, row(number=2, start=14500), peer, row(2, 2, 12000)])
    assert out["batches"]["other"]["long_gaps_overlapping_peer_long_site_gap"] == 1
    assert out["site_batches"] == {"short": {"gaps": 1, "long_gaps": 1}}
    assert out["single_site_calls"] == {"quarry": {"gaps": 1, "long_gaps": 1}}
    assert "quarry" not in out["tools"]  # no RPC span for the search


@pytest.mark.parametrize("returned,limit,expected", [
    (3, "3", "filled"), (0, 1, "short"), (None, 1, "error"), (2, 1, "unknown"),
    (0, True, "unknown"), (2, 51, "unknown"),
])
def test_site_limits_unknown_labels_and_missing_final_gap(returned, limit, expected):
    call, reply = site_call("private", returned, limit=limit)
    record = dict(row(), tool_calls=[call], tool_results=[reply])
    assert not analyze([record])["site_batches"]
    out = analyze([record, row(number=2, start=1200)])
    assert out["site_batches"] == {expected: {"gaps": 1, "long_gaps": 0}}
    assert "private" not in json.dumps(out)


def test_mixed_site_returns_and_partial_batches_are_not_single_call_measurements():
    calls, replies = map(list, zip(site_call("market", 5), site_call("granary", 0)))
    calls[1]["id"] = replies[1]["tool_call_id"] = "second"
    first = dict(row(), tool_calls=calls, tool_results=replies)
    last = row(number=2, start=1200)
    truncated = analyze([first, dict(last, ts=None)])
    assert truncated["coverage"]["site_calls"] == 2
    assert truncated["coverage"]["site_batches_without_gap"] == 1
    assert not truncated["site_batches"]
    for expected, results in [("short", replies), ("unknown", replies[:1]), ("unknown", replies[::-1])]:
        out = analyze([dict(first, tool_results=results), last])
        assert out["coverage"]["site_batches_without_gap"] == 0
        assert out["site_batches"] == {expected: {"gaps": 1, "long_gaps": 0}}
        assert not out["single_site_calls"]
    replies[0]["result"] = {"error": "refused"}
    assert "error" in analyze([first, last])["site_batches"]


def test_site_replies_include_final_and_untimed_rounds_separately_by_seat():
    hidden, reply = site_call("hunters_post", None)
    reply["result"] = {"status": 400,
                       "error": "cannot build hunters_post: this mission's build menu does not offer it"}
    first = dict(row(), tool_calls=[hidden], tool_results=[reply])
    legacy = {"player": 2, "turn": 1, "round": 1}
    calls, results = zip(*(site_call("hunters_post", n) for n in [0, 2, 5]))
    for i, (call, result) in enumerate(zip(calls, results)):
        call["id"] = result["tool_call_id"] = str(i)
    legacy.update(tool_calls=list(calls), tool_results=list(results))
    out = analyze([first, legacy])
    assert out["site_replies"] == {"p1": {"hunters_post": {"menu_hidden": 1}},
                                   "p2": {"hunters_post": {"empty": 1, "short": 1, "filled": 1}}}
    assert out["coverage"]["site_batches_without_gap"] == 2
    assert not out["site_batches"]
    assert "build menu" not in json.dumps(out)


def test_site_reply_rejects_missing_ids_and_does_not_count_other_errors_as_menu_evidence():
    call, reply = site_call("armory", None)
    reply["result"] = {"status": 400, "error": "cannot build hunters_post: this mission's build menu does not offer it"}
    record = dict(row(), tool_calls=[call], tool_results=[reply])
    assert analyze([record])["site_replies"]["p1"]["armory"] == {"error": 1}
    del call["id"], reply["tool_call_id"]
    assert analyze([record])["site_replies"]["p1"]["armory"] == {"unknown": 1}


def test_single_site_gaps_use_that_calls_reply_and_require_a_following_round():
    rows = []
    for number, (start, returned) in enumerate(
            [(0, 0), (12000, 2), (24000, 5), (35000, None), (36500, 0)], 1):
        call, reply = site_call("armory", returned)
        rows.append(dict(row(number=number, start=start), tool_calls=[call], tool_results=[reply]))
    out = analyze(reversed(rows))
    assert out["single_site_by_reply"] == {"armory": {
        "empty": {"gaps": 1, "long_gaps": 1}, "short": {"gaps": 1, "long_gaps": 1},
        "filled": {"gaps": 1, "long_gaps": 0}, "error": {"gaps": 1, "long_gaps": 0}}}
    assert out["single_site_calls"]["armory"] == {"gaps": 4, "long_gaps": 2}
    assert out["site_replies"]["p1"]["armory"]["empty"] == 2
    assert out["site_batches"]["short"] == {"gaps": 2, "long_gaps": 2}
    assert "private" not in json.dumps(out)
    rows[0]["tool_calls"].append({"function": {"name": "look"}})
    assert "empty" not in analyze(rows)["single_site_by_reply"]["armory"]
