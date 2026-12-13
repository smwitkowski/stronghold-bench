"""Exact, clock-independent checks for the private timing join."""
import json
from hashlib import sha256

import pytest

from eval.server_timing import analyze_episode


def episode():
    log = [{"kind": "start", "seq": 0}]
    messages, records = [], []
    for p, cmd, args in [(1, "find_sites", {"building": "armory", "limit": 5}), (2, "look", {"x": 10, "y": 20})]:
        for name, arg in [("state", {}), ("events", {"since": 0, "limit": 20}), (cmd, args)]:
            seq = len(log)
            log.append(dict(seq=seq, kind="input", player=p, slice=0, cmd=name, args=arg, mac=f"{seq:064x}"))
        request = dict(args, limit="5") if p == 1 else args
        messages.append(dict(match_id="private", turn=1, slice=0, player=p, round=1, elapsed_ms=10,
                             tool_calls=[{"id": "a", "function": {"name": cmd, "arguments": json.dumps(request)}}],
                             tool_results=[{"tool_call_id": "a", "result": {"result": []}}],
                             timing_spans=[dict(phase="tool", call_index=0, offset_ms=10,
                                                duration_ms=25 if p == 1 else 15)]))
        # Relative server times are unrelated to the LLM's clock.
        marks = (0, 1, 3, 4, 5, 22) if p == 1 else (10, 11, 12, 13, 22, 24)
        record = dict(input_seq=seq, input_digest=sha256(log[-1]["mac"].encode()).hexdigest())
        for key, ms in zip(("arrived", "dispatched", "worker", "waiting", "acquired", "returned"), marks):
            record[key + "_ns"] = ms * 1_000_000
        if p == 1:
            record.update(region_ns=1_000_000, search_started_ns=7_000_000, search_ns=13_000_000,
                          probe_ns=8_000_000, probes=2)
        records.append(record)
    return log, messages, records


def test_pair_order_is_independent_of_worker_completion_and_client_clock():
    log, rows, records = episode()
    out = analyze_episode(log, reversed(rows), reversed(records))
    assert out["coverage"] == {"aligned_seat_turns": 2, "aligned_calls": 2, "paired_calls": 2}
    assert out["tools"]["find_sites"] == {
        "calls": 1, "client_ms": 25, "server_ms": 22, "before_dispatch_ms": 1, "worker_queue_ms": 2,
        "before_condition_ms": 1, "condition_wait_ms": 1, "after_acquire_ms": 17, "region_ms": 1,
        "region_samples": 1, "search_ms": 13, "search_samples": 1, "probe_ms": 8, "probes": 2, "probe_samples": 1}
    assert out["tools"]["look"]["condition_wait_ms"] == 9
    assert out["tools"]["look"]["wait_during_peer_search_ms"] == 7
    assert "private" not in json.dumps(out) and "armory" not in json.dumps(out)
    assert all(r["input_digest"] not in json.dumps(out) for r in records)


def test_missing_historical_measurements_never_create_durations():
    log, rows, records = episode()
    for row in rows:
        del row["timing_spans"]
    out = analyze_episode(log, rows)
    assert out["coverage"]["missing_tool_spans"] == out["coverage"]["missing_server_spans"] == 2
    assert out["tools"] == analyze_episode(log, rows, records)["tools"] == {}


def test_detailed_search_separates_initial_candidates_from_completed_probes():
    log, rows, records = episode()
    records[0].update(candidates=250, enumeration_ns=3_000_000)
    search = analyze_episode(log, rows, records)["tools"]["find_sites"]
    assert search["candidates"] == 250 and search["probes"] == 2
    assert search["enumeration_ms"] == 3 and search["enumeration_samples"] == 1
    assert search["probe_ms"] == 8 and search["search_ms"] == 13
    records[0].update(candidates=0, probes=0, probe_ns=0)
    empty = analyze_episode(log, rows, records)["tools"]["find_sites"]
    assert empty["candidates"] == empty["probes"] == 0
    del records[0]["probes"], records[0]["probe_ns"]
    assert analyze_episode(log, rows, records)["coverage"]["invalid_records"] == 1


@pytest.mark.parametrize("update,counter", [
    ({"waiting_ns": -1}, "invalid_records"), ({"waiting_ns": True}, "invalid_records"),
    ({"worker_ns": 5_000_000}, "invalid_records"), ({"input_digest": "private"}, "unlinked_records"),
    ({"input_seq": True}, "unlinked_records"), ({"probes": 0}, "invalid_records"),
    ({"probe_ns": 13_000_001}, "invalid_records"), ({"search_started_ns": 5_000_000}, "invalid_records"),
    ({"search_ns": 18_000_000}, "invalid_records"), ({"returned_ns": 25_500_001}, "duration_conflicts"),
    ({"candidates": 2}, "invalid_records"), ({"enumeration_ns": 0}, "invalid_records"),
    ({"candidates": 1, "enumeration_ns": 1}, "invalid_records"),
    ({"candidates": True, "enumeration_ns": 1}, "invalid_records"),
    ({"candidates": 2, "enumeration_ns": -1}, "invalid_records"),
    ({"candidates": 2, "enumeration_ns": 5_000_001}, "invalid_records")])
def test_conflicting_server_records_are_not_charged_to_calls(update, counter):
    log, rows, records = episode()
    records[0].update(update)
    out = analyze_episode(log, rows, records)
    assert out["coverage"][counter] == 1
    assert set(out["tools"]) == {"look"}
    assert "wait_during_peer_search_ms" not in out["tools"]["look"]


def test_duplicate_record_and_partial_receipts():
    log, rows, records = episode()
    rows[1]["tool_results"] = []
    out = analyze_episode(log, rows, records + [records[0]])
    assert out["coverage"]["duplicate_records"] == 1
    assert set(out["tools"]) == {"look"}
    del rows[1]["timing_spans"]
    assert analyze_episode(log, rows, records)["coverage"]["ambiguous_seat_turns"] == 1


@pytest.mark.parametrize("failure", ["retry", "gap", "duplicate", "wrong_argument", "id", "duplicate_span", "parse"])
def test_ambiguous_alignment_does_not_shift_one_seat_onto_another(failure):
    log, rows, records = episode()
    if failure == "retry":
        log.append(dict(log[-1], seq=len(log)))
    elif failure == "gap":
        rows[1]["round"] = 2
    elif failure == "duplicate":
        rows.append(rows[1])
    elif failure == "wrong_argument":
        log[-1]["args"]["x"] = 40
    elif failure == "id":
        rows[1]["tool_results"][0]["tool_call_id"] = "wrong"
    elif failure == "duplicate_span":
        rows[1]["timing_spans"] *= 2
    else:
        rows[1]["tool_results"][0]["result"] = {"stage": "parse"}
    out = analyze_episode(log, rows, records)
    assert out["coverage"]["ambiguous_seat_turns"] == 1
    assert set(out["tools"]) == {"find_sites"}


def test_reject_cross_episode_or_broken_sequences():
    log, rows, records = episode()
    with pytest.raises(ValueError, match="one match"):
        analyze_episode(log, [rows[0], dict(rows[1], match_id="other")], records)
    with pytest.raises(ValueError, match="contiguous"):
        analyze_episode(log[:2] + log[3:], rows, records)


def test_partial_dispatch_keeps_a_measured_call_but_never_crosses_a_hole():
    log, rows, records = episode()
    rows[0]["tool_results"] = []
    rows[0]["tool_calls"] *= 2
    assert analyze_episode(log, rows, records)["coverage"]["paired_calls"] == 2
    rows[0]["timing_spans"][0]["call_index"] = 1
    assert analyze_episode(log, rows, records)["coverage"]["ambiguous_seat_turns"] == 1


def test_server_clock_order_follows_the_condition_and_not_worker_return_order():
    log, rows, records = episode()
    records[0]["returned_ns"] = 25_000_000  # Overlaps worker 2 after release.
    assert analyze_episode(log, rows, records)["coverage"]["paired_calls"] == 2
    records[1]["acquired_ns"] = 19_000_000  # Impossible while worker 1 is searching.
    with pytest.raises(ValueError, match="server clocks"):
        analyze_episode(log, rows, records)


def test_argument_comparison_distinguishes_true_from_one_and_hides_unknown_commands():
    log, rows, records = episode()
    log[-1]["args"]["x"] = True
    rows[-1]["tool_calls"][0]["function"]["arguments"] = '{"x":1,"y":20}'
    assert analyze_episode(log, rows, records)["coverage"]["ambiguous_seat_turns"] == 1
    log[-1]["cmd"] = rows[-1]["tool_calls"][0]["function"]["name"] = "private"
    assert "private" not in json.dumps(analyze_episode(log, rows, records))


def test_probe_exchange_coverage_and_legacy_records():
    log, rows, records = episode()
    before = analyze_episode(log, rows, records)["tools"]["find_sites"]
    assert "probe_ack_ms" not in before
    details = dict(probe_dispatch_ns=300_000, probe_ack_ns=6_500_000, probe_acks=2,
                   probe_ack_reads=4, probe_first_read_acks=1)
    records[0].update(details)
    stats = analyze_episode(log, rows, records)["tools"]["find_sites"]
    assert stats["probe_dispatch_ms"] == 0.3 and stats["probe_ack_ms"] == 6.5
    assert stats["probe_ack_samples"] == 1 and stats["probe_acks"] == 2
    assert stats["probe_ack_reads"] == 4 and stats["probe_first_read_acks"] == 1
    assert stats["probe_ms"] == before["probe_ms"]
    for key in details:
        partial = records[0].copy()
        del partial[key]
        assert analyze_episode(log, rows, [partial, records[1]])["coverage"]["invalid_records"] == 1
    for change in (dict(probe_dispatch_ns=-1), dict(probe_ack_ns=7_700_001), dict(probe_acks=True),
                   dict(probe_acks=3), dict(probe_ack_reads=2), dict(probe_first_read_acks=2),
                   dict(probe_first_read_acks=3), dict(probe_ack_reads="private")):
        out = analyze_episode(log, rows, [{**records[0], **change}, records[1]])
        assert out["coverage"]["invalid_records"] == 1 and "private" not in json.dumps(out)
    assert analyze_episode(log, rows, [records[0], {**records[1], **details}])["coverage"]["invalid_records"] == 1
