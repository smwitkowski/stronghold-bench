import json
from decimal import Decimal

import pytest

from eval import league


def test_two_providers_full_rate_and_reported_cost(tmp_path):
    meter = league.BudgetMeter(tmp_path / "spend.jsonl", 10, {
        "anthropic/claude": [2, 10], "openai/model": [4, 20],
    })
    a = meter.reserve("anthropic/claude", 1000, 100)
    b = meter.reserve("openai/model", 1000, 100)
    # Cached prompt tokens are included in prompt_tokens, not added or discounted.
    assert meter.record_actual("anthropic/claude", 1000, 100, cost="0.0001",
                               cached_tokens=900, is_byok=True, reserved_charge=a) == Decimal("0.003")
    # completion_tokens already includes provider-reported reasoning tokens.
    assert meter.record_actual("openai/model", 1000, 100, cost="0.02", reserved_charge=b) == Decimal("0.02")
    usage = [json.loads(line) for line in (tmp_path / "usage.jsonl").read_text().splitlines()]
    assert usage[0]["cached_tokens"] == 900
    assert usage[0]["provider_cost"] == "0.0001"
    assert meter.actual_cost == Decimal("0.023")
    assert sum(Decimal(row["charge"]) for row in map(json.loads, (tmp_path / "spend.jsonl").read_text().splitlines())) == Decimal("0.023")


def test_missing_provider_price_fails_before_either_player_runs(tmp_path, monkeypatch):
    def runner(*args, **kwargs):
        pytest.fail("match started without all prices")
    monkeypatch.setattr(league, "run_match", runner)
    rows = [{"match_id": "m", "p1": "llm:anthropic/claude", "p2": "llm:openai/model"}]
    with pytest.raises(ValueError, match="missing explicit pricing for openai/model"):
        league.run_league(rows, tmp_path, runner, prices={"anthropic/claude": [1, 1]})
    with pytest.raises(ValueError, match="missing explicit pricing"):
        league.BudgetMeter(tmp_path / "spend.jsonl", 1, {}).record_actual("missing", 1, 1, cost=0)


def test_budget_stopped_resume_reads_prior_spend(tmp_path, monkeypatch):
    dispatched = []
    def runner(row, path, *, meter, max_seconds):
        try:
            meter.reserve("openai/model", 1000, 0)
        except ValueError as exc:
            assert "league budget exceeded" in str(exc)
        else:
            dispatched.append(row["match_id"])
        return {"status": "unfinished", "unfinished_reason": "budget"}, b"key"
    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True, "outcome": None})
    rows = [{"match_id": "m", "p1": "llm:openai/model", "p2": "cpu"}]
    for _ in range(2):
        league.run_league(rows, tmp_path, runner, budget=0.001, prices={"openai/model": [1, 1]})
    assert dispatched == ["m"]
    assert len((tmp_path / "spend.jsonl").read_text().splitlines()) == 1
    assert all(json.loads(line)["status"] == "budget_stopped" for line in (tmp_path / "results.jsonl").read_text().splitlines())
