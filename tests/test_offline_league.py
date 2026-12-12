"""League persistence tests with local runners and synthetic audit summaries."""

import json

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
