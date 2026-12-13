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
    # BYOK provider cost does not represent the full inference charge.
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
    def runner(row, path, *, meter, max_seconds, max_output_tokens, **_):
        try:
            meter.reserve("openai/model", 1000, 0, match_id=row["match_id"])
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


def _stopped_runner(dispatched):
    def runner(row, path, *, meter, **_):
        dispatched.append(row["match_id"])
        return {"status": "unfinished", "unfinished_reason": "budget"}, b"key"
    return runner


@pytest.mark.parametrize("case", ["stopped_without_ledger", "spend_without_result", "usage_without_result",
                                  "finished_without_ledger", "paid_stop_with_empty_ledger"])
def test_incomplete_paid_history_fails_closed(tmp_path, monkeypatch, case):
    dispatched = []
    runner = _stopped_runner(dispatched)
    monkeypatch.setattr(league, "run_match", runner)
    rows = [{"match_id": "m", "p1": "llm:openai/model", "p2": "cpu"}]
    if case == "stopped_without_ledger":
        (tmp_path / "results.jsonl").write_text(json.dumps({**rows[0], "status": "budget_stopped", "requests": 1, "cost": 1}) + "\n")
    elif case == "finished_without_ledger":
        (tmp_path / "results.jsonl").write_text(json.dumps({"match_id": "old", "status": "finished", "requests": 1, "cost": 1}) + "\n")
    elif case == "paid_stop_with_empty_ledger":
        (tmp_path / "results.jsonl").write_text(json.dumps({**rows[0], "status": "budget_stopped", "requests": 1, "cost": 1}) + "\n")
        (tmp_path / "spend.jsonl").touch()
    else:
        name = "spend.jsonl" if case == "spend_without_result" else "usage.jsonl"
        (tmp_path / name).write_text(json.dumps({"model": "openai/model", "charge": "1", "match_id": "m"}) + "\n")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(RuntimeError, match="reconcile manually"):
        league.run_league(rows, tmp_path, runner, budget=2, prices={"openai/model": [1, 1]})
    assert dispatched == []
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.name != ".league.lock"} == before


def test_zero_cost_stop_with_empty_ledger_still_retries(tmp_path, monkeypatch):
    dispatched = []
    runner = _stopped_runner(dispatched)
    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True, "outcome": None})
    rows = [{"match_id": "m", "p1": "llm:openai/model", "p2": "cpu"}]
    (tmp_path / "results.jsonl").write_text(json.dumps({**rows[0], "status": "budget_stopped", "requests": 0, "cost": 0.0}) + "\n")
    (tmp_path / "spend.jsonl").touch()
    league.run_league(rows, tmp_path, runner, budget=1, prices={"openai/model": [1, 1]})
    assert dispatched == ["m"]


def test_budget_stop_with_later_terminal_episode_fails_closed(tmp_path, monkeypatch):
    dispatched = []
    runner = _stopped_runner(dispatched)
    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True, "outcome": None})
    rows = [{"match_id": "m", "p1": "llm:openai/model", "p2": "cpu", "seed": 1}]
    league.run_league(rows, tmp_path, runner, budget=1, prices={"openai/model": [1, 1]})
    (tmp_path / "spend.jsonl").touch()
    (tmp_path / "m.jsonl").write_text(json.dumps({"kind": "match_end", "outcome": {"winner": 1}}) + "\n")
    with pytest.raises(RuntimeError, match="terminal episode"):
        league.run_league(rows, tmp_path, runner, budget=1, prices={"openai/model": [1, 1]})
    assert dispatched == ["m"]


def test_actual_settlement_releases_reservation_for_later_requests(tmp_path):
    path = tmp_path / "spend.jsonl"
    meter = league.BudgetMeter(path, 1, {"m": [1, 1]})
    reserved = meter.reserve("m", 1_000_000, 0)
    assert meter.record_actual("m", 500_000, 0, cost="0.1", reserved_charge=reserved) == Decimal("0.1")
    resumed = league.BudgetMeter(path, 1, {"m": [1, 1]})
    resumed.reserve("m", 900_000, 0)
    assert sum(Decimal(json.loads(line)["charge"]) for line in path.read_text().splitlines()) == Decimal("1.0")
    assert meter.cost == Decimal("0.1")


def test_actual_settlement_charges_overage_and_guards_zero_cost(tmp_path):
    path = tmp_path / "spend.jsonl"
    meter = league.BudgetMeter(path, 1, {"m": [1, 1]})
    reserved = meter.reserve("m", 100_000, 0)
    assert meter.record_actual("m", 200_000, 0, cost=0, reserved_charge=reserved) == Decimal("0.2")
    assert meter.cost == Decimal("0.2")
    with pytest.raises(ValueError, match="budget"):
        league.BudgetMeter(path, 1, {"m": [1, 1]}).reserve("m", 900_000, 0)


def test_unterminated_valid_ledgers_keep_prior_bytes_and_budget(tmp_path):
    spend = tmp_path / "spend.jsonl"
    usage = tmp_path / "usage.jsonl"
    prior = '{"model":"fixture-α","charge":"0.1"}'.encode()
    for path in (spend, usage):
        path.write_bytes(prior)
    meter = league.BudgetMeter(spend, 1, {"m": [1, 1]})
    reserved = meter.reserve("m", 900_000, 0)
    assert spend.read_bytes().startswith(prior + b"\n")
    # The adjustment path must handle the same valid JSONL boundary.
    spend.write_bytes(spend.read_bytes().rstrip(b"\n"))
    meter.record_actual("m", 800_000, 0, reserved_charge=reserved)
    assert usage.read_bytes().startswith(prior + b"\n")
    assert len(league.read_log(usage)) == 2
    assert sum(Decimal(r["charge"]) for r in league.read_log(spend)) == Decimal("0.9")
    resumed = league.BudgetMeter(spend, 1, {"m": [1, 1]})
    with pytest.raises(ValueError, match="budget"):
        resumed.reserve("m", 100_001, 0)
    resumed.reserve("m", 100_000, 0)
    assert sum(Decimal(r["charge"]) for r in league.read_log(spend)) == 1


@pytest.mark.parametrize("name", ["spend.jsonl", "usage.jsonl"])
def test_torn_ledger_tail_is_not_extended(tmp_path, name):
    path = tmp_path / name
    prior = b'{"charge":"0.01"}\n{"charge":'
    path.write_bytes(prior)
    meter = league.BudgetMeter(tmp_path / "spend.jsonl", 1, {"m": [1, 1]})
    with pytest.raises(json.JSONDecodeError):
        if name == "spend.jsonl":
            meter.reserve("m", 1, 0)
        else:
            meter.record_actual("m", 1, 0)
    assert path.read_bytes() == prior


def _paid_stop(tmp_path, monkeypatch):
    """Leave a recorded budget stop and a real $0.001 reservation behind."""
    dispatched = []

    def runner(row, path, *, meter, **_):
        dispatched.append(row["match_id"])
        meter.reserve("openai/model", 1000, 0, match_id=row["match_id"])
        return {"status": "unfinished", "unfinished_reason": "budget"}, b"key"

    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True, "outcome": None})
    rows = [{"match_id": "m", "p1": "llm:openai/model", "p2": "cpu", "seed": 1}]
    league.run_league(rows, tmp_path, runner, budget=1, prices={"openai/model": [1, 1]})
    return rows, runner, dispatched


@pytest.mark.parametrize("suffix", [".jsonl", ".p1.messages.jsonl"])
def test_hard_linked_retry_destination_cannot_replace_spend(tmp_path, monkeypatch, suffix):
    import os
    rows, runner, dispatched = _paid_stop(tmp_path, monkeypatch)
    spend = tmp_path / "spend.jsonl"
    prior = spend.read_bytes()
    os.link(spend, tmp_path / ("m" + suffix))
    with pytest.raises(RuntimeError, match="linked"):
        league.run_league(rows, tmp_path, runner, budget=1, prices={"openai/model": [1, 1]})
    assert dispatched == ["m"] and spend.read_bytes() == prior


def test_lock_linked_to_spend_is_refused_before_dispatch(tmp_path, monkeypatch):
    import fcntl
    rows, _, dispatched = _paid_stop(tmp_path, monkeypatch)
    spend = tmp_path / "spend.jsonl"
    (tmp_path / ".league.lock").unlink()
    (tmp_path / ".league.lock").symlink_to(spend)
    prior = spend.read_bytes()

    # A real meter would block forever on the owner's lock; probe without waiting.
    def probe(row, path, **_):
        dispatched.append(row["match_id"])
        with spend.open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return {"status": "unfinished", "unfinished_reason": "budget"}, b"key"

    monkeypatch.setattr(league, "run_match", probe)
    with pytest.raises(RuntimeError, match="linked"):
        league.run_league(rows, tmp_path, probe, budget=1, prices={"openai/model": [1, 1]})
    assert dispatched == ["m"] and spend.read_bytes() == prior


@pytest.mark.parametrize("name", ["SPEND", "RESULTS"])
def test_str_enum_match_id_is_refused_before_reservation(tmp_path, monkeypatch, name):
    from enum import Enum

    class M(str, Enum):
        SPEND = "spend"
        RESULTS = "results"

    dispatched = []
    runner = _stopped_runner(dispatched)
    monkeypatch.setattr(league, "run_match", runner)
    spend = tmp_path / "spend.jsonl"
    spend.write_text(json.dumps({"model": "openai/model", "charge": "0.5"}) + "\n")
    prior = spend.read_bytes()
    rows = [{"match_id": M[name], "p1": "llm:openai/model", "p2": "cpu", "seed": 1}]
    with pytest.raises(ValueError, match="plain str"):
        league.run_league(rows, tmp_path, runner, budget=2, prices={"openai/model": [1, 1]})
    assert dispatched == [] and spend.read_bytes() == prior


def test_refunded_reservation_in_usage_does_not_block_retry(tmp_path, monkeypatch):
    # A's context retry was refunded then denied; usage re-records the refund.
    dispatched = []
    runner = _stopped_runner(dispatched)
    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True, "outcome": None})
    rows = [{"match_id": m, "p1": "llm:openai/model", "p2": "cpu", "seed": 1} for m in ("A", "B")]
    records = {
        "results.jsonl": [{**rows[0], "status": "budget_stopped", "cost": 0.00002},
                          {**rows[1], "status": "finished", "cost": 0.00002}],
        "spend.jsonl": [{"charge": "0.012288", "match_id": "A"},
                        {"charge": "-0.012268", "kind": "actual_adjustment", "match_id": "A"},
                        {"charge": "0.012288", "match_id": "A"},
                        {"charge": "-0.012288", "kind": "actual_adjustment", "match_id": "A"},
                        {"charge": "0.000020", "match_id": "B"}],
        "usage.jsonl": [{"charge": "0.000020", "match_id": "A"}, {"charge": "0.012288", "match_id": "A"},
                        {"charge": "0.000020", "match_id": "B"}],
    }
    for name, lines in records.items():
        (tmp_path / name).write_text("".join(json.dumps(r) + "\n" for r in lines))
    league.run_league(rows, tmp_path, runner, budget=0.03, prices={"openai/model": [0, 1]})
    assert dispatched == ["A"]


@pytest.mark.parametrize("shortfall", ["0", "0.01"])
def test_float_rounding_tolerance_scales_with_totals(tmp_path, monkeypatch, shortfall):
    dispatched = []
    runner = _stopped_runner(dispatched)
    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True, "outcome": None})
    exact = "12345.67890123456801"
    stopped = json.dumps({"match_id": "m", "p1": "llm:openai/model", "p2": "cpu", "status": "budget_stopped",
                          "cost": float(exact)}) + "\n"
    (tmp_path / "results.jsonl").write_text(stopped * 2000)
    charges = [json.dumps({"charge": exact, "match_id": "m"}) + "\n"] * 2000
    charges.append(json.dumps({"charge": "-" + shortfall, "match_id": "m"}) + "\n")
    (tmp_path / "spend.jsonl").write_text("".join(charges))
    rows = [{"match_id": "m", "p1": "llm:openai/model", "p2": "cpu", "seed": 1}]
    run = lambda: league.run_league(rows, tmp_path, runner, budget=3e7, prices={"openai/model": [1, 1]})
    if shortfall == "0":
        run()
        assert dispatched == ["m"]
    else:
        with pytest.raises(RuntimeError, match="reconcile manually"):
            run()
        assert dispatched == []
