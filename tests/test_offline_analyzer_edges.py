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
from tests.test_market_trace import blocked, build, execution, log
from tests.test_server_correlation import episode
from tests.test_trace_timing import row, site_call

ROOT = Path(__file__).resolve().parents[1]
SECRET = "private-secret"


def run_module(module, *args):
    out = subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    assert SECRET not in out
    return json.loads(out)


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


def test_market_trace_rejects_torn_logs_without_echoing_them(tmp_path):
    path = write_jsonl(tmp_path / "m.jsonl", log(*build(1)), tail=b'{"error": "' + SECRET.encode())
    with pytest.raises(ValueError) as error:
        market_trace.main([str(path)])
    assert SECRET not in str(error.value)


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
