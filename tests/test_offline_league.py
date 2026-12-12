"""League persistence tests with local runners and synthetic audit summaries."""

import gc
import json
import weakref
from concurrent.futures import as_completed
from threading import Event

import pytest

from eval import league
from eval.verify import read_log


def test_schedule_encodes_player_names_and_keeps_seat_order():
    rows = league.schedule(["llm:x/y", "a b"], [3, 1])
    unit = "llm%3Ax%2Fy-vs-a%20b-s3"
    assert [row["seed"] for row in rows] == [3, 3, 1, 1]
    assert [row["unit_id"] for row in rows[:2]] == [unit, unit]
    assert [row["match_id"] for row in rows[:2]] == [unit + "-1", unit + "-2"]
    assert [(row["p1"], row["p2"]) for row in rows[:2]] == [
        ("llm:x/y", "a b"), ("a b", "llm:x/y"),
    ]


def test_cli_defers_pair_generation_until_resume_filter(tmp_path, monkeypatch):
    players = ["a/b", "c d", "e"]
    expected = league.schedule(players, [3, 1], "custom")
    assert isinstance(expected, list)
    received = []
    encoded = []
    quote = league.quote

    def track_quote(player, **kwargs):
        encoded.append(player)
        return quote(player, **kwargs)

    def consume(rows, *args, **kwargs):
        assert not encoded
        received.extend(rows)

    monkeypatch.setattr(league, "quote", track_quote)
    monkeypatch.setattr(league, "run_league", consume)
    league.main(["--players", *players, "--seeds", "3", "1", "--scenario", "custom",
                 "--output", str(tmp_path)])
    assert received == expected
    assert encoded == players  # Reuse each name across opponents and seeds.


def test_resume_rejects_truncated_history_before_dispatch(tmp_path):
    rows = league.schedule(["a", "b"], [1])
    path = tmp_path / "results.jsonl"
    history = json.dumps(rows[0]) + '\n\n{"match_id":'
    path.write_text(history)

    def runner(row, log_path):
        pytest.fail("dispatched a match before reading the entire history")

    with pytest.raises(json.JSONDecodeError):
        league.run_league(rows, tmp_path, runner, continue_on_error=True)
    assert path.read_text() == history


@pytest.mark.parametrize("opponent,cost,error", [
    ("llm:unpriced", 1, "missing explicit pricing for unpriced"),
    ("rush", 2, "league budget exceeded"),  # Each row fits alone, but not together.
    ("rush", -1, "league budget exceeded"),
])
def test_invalid_retry_blocks_entire_pending_batch(tmp_path, monkeypatch, opponent, cost, error):
    first = {"match_id": "new", "p1": "llm:model", "p2": "rush", "budget": 1}
    retry = dict(first, match_id="retry", p2=opponent, budget=cost)
    path = tmp_path / "results.jsonl"
    history = json.dumps(dict(retry, status="budget_stopped")) + "\n"
    path.write_text(history)
    calls = []

    def runner(row, log_path, **kwargs):
        calls.append(row)
        pytest.fail("match started before the full batch was checked")

    monkeypatch.setattr(league, "run_match", runner)
    with pytest.raises(ValueError, match=error):
        league.run_league(iter([first, retry]), tmp_path, runner, jobs=2, budget=2,
                          prices={"model": [1, 1]}, continue_on_error=True)
    assert calls == []
    assert path.read_text() == history
    assert not (tmp_path / "spend.jsonl").exists()


def test_resume_excludes_completed_matches_from_pricing_and_budget_checks(tmp_path, monkeypatch):
    done = {"match_id": "done", "p1": "llm:retired", "p2": "rush", "budget": 1}
    retry = dict(done, match_id="retry", p1="llm:current", budget=2)
    prior = [dict(done, status="finished"), dict(retry, status="budget_stopped")]
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in prior))
    calls = []

    def runner(row, log_path, **kwargs):
        calls.append(row)
        return {"winner": 1}, b"test"

    outcome = {"winner": 1}
    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": outcome})
    league.run_league(iter([done, retry]), tmp_path, runner, budget=2, prices={"current": [1, 1]})
    assert calls == [retry]
    assert read_log(path) == prior + [dict(retry, winner=1, outcome=outcome)]


def test_resume_skips_any_prior_non_budget_attempt(tmp_path, monkeypatch):
    rows = league.schedule(["a", "b"], [1, 2])
    prior = [dict(row, status=status) for row, status in zip(
        rows, ["error", "unfinished", "finished", "budget_stopped"], strict=True
    )]
    prior.append(dict(rows[2], status="budget_stopped"))
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in prior))
    calls = []

    def runner(row, log_path):
        calls.append(row)
        return {"winner": None}, b"test"

    outcome = {"winner": None}
    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": outcome})
    assert league.run_league(rows, tmp_path, runner) == path
    assert calls == [rows[3]]
    assert read_log(path) == prior + [dict(rows[3], winner=None, outcome=outcome)]


@pytest.mark.parametrize("status,outcome", [("unfinished", None), ("finished", {"winner": 1})])
def test_custom_runner_overrun_preserves_usage_on_error(tmp_path, monkeypatch, status, outcome):
    row = {"match_id": "m", "budget": 1}
    usage = {"cost": 2, "actual_cost": 1.5, "requests": 3}

    def runner(row, path):
        return dict(usage, status=status, winner=1), b"test"

    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": outcome})
    path = league.run_league([row], tmp_path, runner, continue_on_error=True)
    assert read_log(path) == [dict(row, **usage, status="error", winner=None, outcome=None,
                                   error="ValueError: match exceeded reserved budget")]


@pytest.mark.parametrize("continue_on_error", [False, True], ids=["abort", "continue"])
def test_audit_failure_preserves_only_reported_usage(tmp_path, monkeypatch, continue_on_error):
    row = {"match_id": "m"}
    usage = {"cost": 0, "requests": 1}  # Zero is reported; actual_cost is unknown.
    failure = OSError("log unreadable")

    def runner(row, path):
        return dict(usage, status="finished", winner=1, seats={"1": {}}), b"test"

    def fail_verify(path, key):
        raise failure

    monkeypatch.setattr(league, "verify", fail_verify)
    if continue_on_error:
        path = league.run_league([row], tmp_path, runner, continue_on_error=True)
        assert read_log(path) == [dict(row, **usage, status="error", winner=None, outcome=None,
                                       error="OSError: log unreadable")]
    else:
        with pytest.raises(OSError) as caught:
            league.run_league([row], tmp_path, runner)
        assert caught.value is failure
        assert getattr(caught.value, "match_usage", None) == usage
        assert not (tmp_path / "results.jsonl").exists()


def test_resume_releases_completed_ids_before_dispatch(tmp_path, monkeypatch):
    class MatchId(str):
        pass

    completed = []

    def history(path):
        match_id = MatchId("done")
        completed.append(weakref.ref(match_id))
        yield {"match_id": match_id}

    def runner(row, path):
        assert row["match_id"] == "new"
        assert completed[0]() is None
        return {"winner": 1}, b"test"

    (tmp_path / "results.jsonl").touch()
    monkeypatch.setattr(league, "_iter_log", history)
    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": {"winner": 1}})
    path = league.run_league([{"match_id": "done"}, {"match_id": "new"}], tmp_path, runner)
    assert [r["match_id"] for r in read_log(path)] == ["new"]


@pytest.mark.parametrize("fail", [False, True], ids=["results", "tracebacks"])
def test_consumed_matches_are_collectible_during_league(tmp_path, monkeypatch, fail):
    class Payload(dict):
        pass

    payloads = []
    inputs = []

    def schedule():
        for item in league.schedule(["a", "b"], [1, 2]):
            row = Payload(item)
            inputs.append(weakref.ref(row))
            yield row

    def runner(row, log_path):
        payload = Payload()
        payloads.append(weakref.ref(payload))
        if fail:
            raise RuntimeError("runner stopped")
        return {"winner": 1, "details": payload}, b"test"

    def completions(futures):
        yield from as_completed(futures)
        # The consumer and the single worker may each still hold their last match.
        gc.collect()
        assert sum(ref() is not None for ref in payloads) <= 2
        assert sum(ref() is not None for ref in inputs) <= 2

    monkeypatch.setattr(league, "as_completed", completions)
    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": {"winner": 1}})
    path = league.run_league(schedule(), tmp_path, runner, continue_on_error=True)
    assert len(read_log(path)) == len(payloads) == len(inputs) == 4


@pytest.mark.parametrize("continue_on_error", [False, True], ids=["abort", "continue"])
def test_parallel_failure_preserves_completed_match_on_resume(
    tmp_path, monkeypatch, continue_on_error
):
    rows = league.schedule(["a", "b"], [1])
    slow, fast = rows
    path = tmp_path / "results.jsonl"
    outcome = {"winner": 1}
    finished = {"status": "finished", "winner": 1}
    first_result = dict(fast, **finished, outcome=outcome)
    first_processed = Event()

    # Hold the first scheduled match until the consumer requests its next result.
    def completions(futures):
        for future in as_completed(futures):
            yield future
            first_processed.set()

    def runner(row, log_path):
        if row == slow:
            assert first_processed.wait(timeout=5)
            assert read_log(path) == [first_result]
            raise RuntimeError("runner stopped")
        return finished, b"test"

    monkeypatch.setattr(league, "as_completed", completions)
    monkeypatch.setattr(
        league, "verify", lambda *_: {"valid": True, "outcome": outcome}
    )
    if continue_on_error:
        league.run_league(rows, tmp_path, runner, jobs=2, continue_on_error=True)
        last_result = dict(
            slow,
            status="error",
            error="RuntimeError: runner stopped",
            winner=None,
            outcome=None,
        )
        assert read_log(path) == [first_result, last_result]
    else:
        with pytest.raises(RuntimeError, match="runner stopped"):
            league.run_league(rows, tmp_path, runner, jobs=2)
        assert read_log(path) == [first_result]
        last_result = dict(slow, **finished, outcome=outcome)

    retries = []

    def retry(row, log_path):
        retries.append(row)
        return finished, b"test"

    league.run_league(rows, tmp_path, retry)
    assert retries == ([] if continue_on_error else [slow])
    assert read_log(path) == [first_result, last_result]
