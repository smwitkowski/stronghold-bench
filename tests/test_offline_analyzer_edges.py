"""Edge cases shared by the offline analyzers: row order, seat isolation, future evidence and redaction."""
import itertools
import json
import subprocess
import sys
from pathlib import Path

import pytest

from eval import market_trace
from eval.server_timing import analyze_episode
from eval.trace_timing import analyze
from tests.test_market_trace import blocked, build, execution, legacy, log
from tests.test_server_correlation import episode
from tests.test_trace_timing import row, site_call

ROOT = Path(__file__).resolve().parents[1]
SECRET = "private-secret"


def run_module(module, *args):
    out = subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    assert SECRET not in out
    return json.loads(out)


def run_failing(module, *args):
    """A failed run exits nonzero with a fixed diagnostic: no traceback, path or contents."""
    done = subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode != 0
    assert SECRET not in done.stdout + done.stderr
    assert "Traceback" not in done.stderr and done.stderr.strip()
    return done.stderr


def write_jsonl(path, rows, tail=b""):
    path.write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in rows) + tail)
    return path


# trace_timing


def timing_rows():
    search = row(tool_ms=12000)
    call, reply = site_call("quarry", 3)
    search.update(tool_calls=[call], tool_results=[reply])
    return [search, row(number=2, start=14500), row(2, tool_ms=11000, name="look"), row(2, 2, 12000),
            dict(row(start=40000), turn=2)]


def test_trace_timing_report_is_independent_of_row_order():
    rows = timing_rows()
    expected = analyze(rows)
    for order in itertools.permutations(rows):
        assert analyze(order) == expected


def test_trace_timing_seats_share_round_numbers_without_mixing_replies():
    rows = timing_rows()
    both = analyze(rows)
    assert "duplicate_rounds" not in both["coverage"]
    assert both["coverage"]["paired_turns"] == 1
    alone = analyze(r for r in rows if r["player"] == 1)
    assert alone["site_replies"] == both["site_replies"] == {"p1": {"quarry": {"short": 1}}}
    assert alone["site_batches"] == both["site_batches"]
    assert "long_gaps_with_peer_long_gap" not in alone["coverage"]


def test_trace_timing_never_closes_a_final_round_with_a_later_turn_or_match():
    final = row(number=1)
    later = [dict(row(start=20000), turn=2), dict(row(start=20000), match_id="other")]
    out = analyze([final, *later])
    assert "gaps" not in out["coverage"] and "gap_seat" not in out["windows_ms"]
    # A following round of the same seat-turn is the only boundary.
    assert analyze([final, row(number=2, start=20000), *later])["coverage"]["gaps"] == 1


def test_trace_timing_cli_reports_aggregates_only(tmp_path):
    rows = timing_rows()
    rows[0]["match_id"] = SECRET
    rows[1]["tool_calls"] = [{"id": SECRET, "function": {"name": SECRET, "arguments": SECRET}}]
    rows[1]["tool_results"] = [{"tool_call_id": SECRET, "result": {"error": SECRET}}]
    rows[1]["note"] = SECRET
    path = write_jsonl(tmp_path / "t.jsonl", rows, tail=b'{"match_id": "' + SECRET.encode())
    out = run_module("eval.trace_timing", path)
    assert out["coverage"]["invalid_rows"] == 1  # torn final line
    assert out["coverage"]["rows"] == len(rows) + 1


# market_trace


@pytest.mark.parametrize("broken", [
    "duplicate_submission", "execution_before_submission", "not_a_dict", "missing_args", "empty",
])
def test_market_trace_rejects_malformed_duplicate_and_out_of_order_rows(broken):
    rows = log(*build(1))
    if broken == "duplicate_submission":
        rows.append(dict(rows[2], seq=3))
    elif broken == "execution_before_submission":
        rows = log(build(1)[0], execution(True), build(1)[1])
    elif broken == "not_a_dict":
        rows.append(None)
    elif broken == "missing_args":
        del rows[1]["args"]
    else:
        rows = []
    with pytest.raises(ValueError):
        market_trace.summarize(rows)


def test_market_trace_cli_hides_errors_and_arguments(tmp_path):
    rows = log(*build(1, error=SECRET), *blocked(3), *blocked(5, player=2))
    rows[3]["args"]["note"] = SECRET
    out = run_module("eval.market_trace", write_jsonl(tmp_path / "m.jsonl", rows))
    assert out["market_other_rejection"] == out["previous_market_other_rejection"] == 1
    assert out["previous_market_none"] == 1  # seat 2 never sees seat 1's market


# server_timing


def test_server_timing_skips_malformed_transcript_rows_without_shifting_others():
    log_rows, rows, records = episode()
    expected = analyze_episode(log_rows, rows, records)
    bad = [None, [], dict(rows[0], turn=2), dict(rows[0], match_id=""), dict(rows[0], round=0)]
    out = analyze_episode(log_rows, bad + rows, records)
    assert out["coverage"].pop("invalid_rows") == len(bad)
    assert out == expected


def test_server_timing_cli_round_trip_counts_torn_server_rows_as_unlinked(tmp_path):
    log_rows, rows, records = episode()
    for r in rows:
        r["match_id"] = SECRET
    log_rows[-1]["args"]["note"] = SECRET
    rows[-1]["tool_calls"][0]["function"]["arguments"] = json.dumps(log_rows[-1]["args"])
    files = [write_jsonl(tmp_path / "episode.jsonl", log_rows),
             write_jsonl(tmp_path / "p1.jsonl", rows[:1]), write_jsonl(tmp_path / "p2.jsonl", rows[1:])]
    server = write_jsonl(tmp_path / "server.jsonl", records, tail=b'{"input_seq": ')
    out = run_module("eval.server_timing", *files, "--server", server)
    assert out["coverage"]["unlinked_records"] == 1
    assert out["coverage"]["paired_calls"] == 2
    expected = analyze_episode(log_rows, rows, records)
    assert out["tools"] == expected["tools"]
    # Without server records, every call stays unmeasured on the server side.
    bare = run_module("eval.server_timing", *files)
    assert bare["tools"] == {} and bare["coverage"]["missing_server_spans"] == 2


# Blockers from the ff7925a review



@pytest.mark.parametrize("schema", [log, legacy])
def test_market_trace_rejects_regressing_slices_before_reading_history(schema):
    shortfall = "market needs 5 wood, 0 stone, 0 gold; have 4, 50, 3088"
    rows = schema(*build(1, error=shortfall, turn=2), *blocked(3, turn=1))
    with pytest.raises(ValueError, match="slice"):
        market_trace.summarize(rows, legacy_adjacent=schema is legacy)
    # The same refusal in the same or an earlier slice is ordinary history.
    ok = market_trace.summarize(schema(*build(1, error=shortfall, turn=1), *blocked(3, turn=1)),
                                legacy_adjacent=schema is legacy)
    assert ok["previous_market_wood_shortfall"] == 1


@pytest.mark.parametrize("submitted,executed", [
    (None, None), (0, False), (0, True), (False, 0), (-1, -1), (0, 0.0), (0, "0"), (0, None),
])
def test_market_trace_requires_plain_nonnegative_queue_orders_for_execution(submitted, executed):
    rows = log(*build(1), dict(execution(True), queue_order=executed), *blocked(4, turn=1))
    for row in rows:
        if row["kind"] == "submission":
            row["queue_order"] = submitted
    with pytest.raises(ValueError):
        market_trace.summarize(rows)
    rows = log(*build(1), execution(True), *blocked(4, turn=1))
    stats = market_trace.summarize(rows)
    assert stats["market_executed"] == stats["previous_market_execution_ok"] == 1
    # The unindexed legacy path never reads queue orders and never claims execution.
    assert "market_executed" not in market_trace.summarize(legacy(*build(1), execution(True)), legacy_adjacent=True)


def test_trace_timing_excludes_out_of_range_tool_spans():
    record = row(tool_ms=12000)
    record["timing_spans"][1]["call_index"] = 100
    out = analyze([record, row(number=2, start=14000)])
    assert out["coverage"]["invalid_spans"] == 1
    assert out["tools"] == {}
    assert "tool_union" not in out["windows_ms"] and "tool_ms" not in out["spans"]
    assert "observed_tool_ms" not in out["batches"]["find_sites"]


@pytest.mark.parametrize("sites", [[None], [{}], [{"x": 1}], [{"x": True, "y": 2}], [{"x": -1, "y": 2}],
                                   [{"x": "1", "y": 2}], [[1, 2]]])
def test_trace_timing_counts_malformed_site_entries_as_unknown(sites):
    call, reply = site_call("quarry", 1, limit=1)
    reply["result"]["result"] = sites
    out = analyze([dict(row(), tool_calls=[call], tool_results=[reply]), row(number=2, start=1200)])
    assert out["site_replies"] == {"p1": {"quarry": {"unknown": 1}}}
    assert out["site_batches"] == {"unknown": {"gaps": 1, "long_gaps": 0}}
    reply["result"]["result"] = [{"x": 100, "y": 120}]
    assert analyze([dict(row(), tool_calls=[call], tool_results=[reply])])["site_replies"] == {
        "p1": {"quarry": {"filled": 1}}}


def test_cli_failures_never_echo_input_paths_or_contents(tmp_path):
    private = tmp_path / SECRET
    private.mkdir()
    missing = private / f"{SECRET}.jsonl"
    garbage = private / f"{SECRET}-garbage.jsonl"
    garbage.write_bytes(b'\xff' + SECRET.encode() + b'\n{"seq": "' + SECRET.encode() + b'"}\n')
    log_rows, rows, records = episode()
    episode_file = write_jsonl(private / f"{SECRET}-episode.jsonl", log_rows)
    transcript = write_jsonl(private / f"{SECRET}-p1.jsonl", rows)
    for module, args in [
        ("eval.trace_timing", [missing]), ("eval.trace_timing", [private]),
        ("eval.market_trace", [missing]), ("eval.market_trace", [garbage]),
        ("eval.market_trace", ["--legacy-adjacent", garbage]),
        ("eval.server_timing", [missing, transcript]), ("eval.server_timing", [episode_file, missing]),
        ("eval.server_timing", [garbage, transcript]),
        ("eval.server_timing", [episode_file, transcript, "--server", missing]),
    ]:
        run_failing(module, *args)
    # Undecodable transcript lines are missing evidence, not a failure, and are never echoed.
    coverage = run_module("eval.trace_timing", garbage)["coverage"]
    assert coverage["rows"] == 2 and coverage["invalid_rows"] == coverage["unkeyed_rows"] == 1


# Blockers from the 918f589 review


@pytest.mark.parametrize("module,args", [
    ("eval.server_timing", ["episode.jsonl", "p1.jsonl", "--server", "server.jsonl", f"/private/{SECRET}/p2.jsonl"]),
    ("eval.market_trace", ["first.jsonl", "--legacy-adjacent", f"/private/{SECRET}/second.jsonl"]),
    ("eval.trace_timing", ["first.jsonl", f"-{SECRET}.jsonl"]),
])
def test_cli_usage_errors_never_echo_arguments(module, args):
    done = subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 2
    assert SECRET not in done.stdout + done.stderr
    assert not done.stdout and "Traceback" not in done.stderr and "usage" in done.stderr


@pytest.mark.parametrize("limit,sites", [
    (1, [{"x": 400, "y": 120}]), (1, [{"x": 100, "y": 400}]), (2, [{"x": 100, "y": 120}, {"x": 100, "y": 120}]),
])
def test_trace_timing_counts_off_map_and_repeated_sites_as_unknown(limit, sites):
    call, reply = site_call("quarry", 1, limit=limit)
    reply["result"]["result"] = sites
    out = analyze([dict(row(), tool_calls=[call], tool_results=[reply]), row(number=2, start=1200)])
    assert out["site_replies"] == {"p1": {"quarry": {"unknown": 1}}}
    assert out["site_batches"] == {"unknown": {"gaps": 1, "long_gaps": 0}}
    assert out["single_site_by_reply"] == {"quarry": {"unknown": {"gaps": 1, "long_gaps": 0}}}
    reply["result"]["result"] = [{"x": 399, "y": 0}, {"x": 0, "y": 399}][:limit]
    assert analyze([dict(row(), tool_calls=[call], tool_results=[reply])])["site_replies"] == {
        "p1": {"quarry": {"filled": 1}}}


def test_trace_timing_parse_refusal_span_is_invalid_and_adds_no_rpc_time():
    refused = row(tool_ms=12000)
    refused["tool_calls"] = [{"id": "a", "function": {"name": "find_sites", "arguments": "{not json"}}]
    refused["tool_results"] = [{"tool_call_id": "a", "result": {
        "error": "invalid JSON arguments; expected a JSON object", "stage": "parse"}}]
    out = analyze([refused, row(number=2, start=14000)])
    assert out["coverage"]["invalid_spans"] == 1
    assert out["tools"] == {} and "tool_ms" not in out["spans"]
    assert "tool_union" not in out["windows_ms"]
    assert all("observed_tool_ms" not in batch for batch in out["batches"].values())
    # The same span with an absent result (a partial dispatch) still counts.
    refused["tool_results"] = []
    assert analyze([refused])["tools"]["find_sites"] == {"calls": 1, "ms": 12000, "missing_results": 1}


def test_run_cli_reports_output_errors_as_output_failures(monkeypatch, capsys):
    from eval import trace_timing

    def broken(*args, **kwargs):
        raise BrokenPipeError
    monkeypatch.setattr("builtins.print", broken)
    with pytest.raises(SystemExit) as stop:
        trace_timing.run_cli(lambda: {}, "trace_timing")
    assert stop.value.code != 0 and "input" not in str(stop.value.code)
