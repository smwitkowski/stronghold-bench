import fcntl
import json
import os
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

import pytest

from env.opponents import LLMOpponent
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


@pytest.mark.parametrize("reserved_tokens, actual_tokens, allowed", [
    pytest.param(750_000, 500_000, True, id="refund-makes-exact-fit"),
    pytest.param(500_000, 500_001, False, id="overage-exceeds-cap"),
])
def test_reservation_sees_settlement_before_lock_acquisition(
    tmp_path, monkeypatch, reserved_tokens, actual_tokens, allowed,
):
    path = tmp_path / "spend.jsonl"
    first = league.BudgetMeter(path, 1, {"m": [1, 1]})
    waiting = league.BudgetMeter(path, 1, {"m": [1, 1]})
    reserved = first.reserve("m", reserved_tokens, 0)

    def settle_before_lock(stream, operation):
        # Let the other meter finish between opening the ledger and acquiring
        # its lock. Restore real locking first so settlement cannot recurse.
        monkeypatch.setattr(league, "fcntl", fcntl)
        first.record_actual("m", actual_tokens, 0, reserved_charge=reserved)
        fcntl.flock(stream, operation)

    monkeypatch.setattr(league, "fcntl", SimpleNamespace(flock=settle_before_lock, LOCK_EX=fcntl.LOCK_EX))
    if allowed:
        assert waiting.reserve("m", 500_000, 0) == Decimal("0.5")
    else:
        with pytest.raises(ValueError, match="budget exceeded"):
            waiting.reserve("m", 500_000, 0)
    assert waiting.cost == (Decimal("0.5") if allowed else 0)
    actual = Decimal(actual_tokens) / 1_000_000
    charges = [Decimal(json.loads(line)["charge"]) for line in path.read_text().splitlines()]
    assert charges == [reserved, actual - reserved] + ([waiting.cost] if allowed else [])


@pytest.mark.parametrize(("tail", "error"), [
    pytest.param(b'{"charge":', json.JSONDecodeError, id="truncated"),
    pytest.param(b'{"model":"m"}\n', KeyError, id="missing-charge"),
    pytest.param(b'{"charge":"unknown"}\n', InvalidOperation, id="invalid-charge"),
])
def test_corrupt_prior_spend_stops_before_dispatch(tmp_path, tail, error):
    def unexpected_request(**kwargs):
        pytest.fail("LLM dispatched with unreadable prior spend")

    spend = tmp_path / "spend.jsonl"
    original = b'{"model":"m","charge":"0.01"}\n' + tail
    spend.write_bytes(original)
    meter = league.BudgetMeter(spend, 1, {"m": [1, 1]})
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unexpected_request)))
    bot = LLMOpponent("m", client=client, meter=meter)

    with pytest.raises(error):
        bot.step(SimpleNamespace(state=dict))
    assert meter.cost == meter.actual_cost == 0
    assert spend.read_bytes() == original
    assert not (tmp_path / "usage.jsonl").exists()
    with spend.open("r+") as reader:
        fcntl.flock(reader, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_reservation_sync_failure_stops_before_dispatch(tmp_path, monkeypatch):
    def fail_sync(fd):
        raise OSError("reservation sync failed")

    def unexpected_request(**kwargs):
        pytest.fail("LLM dispatched without a synced reservation")

    monkeypatch.setattr(league, "os", SimpleNamespace(fsync=fail_sync))
    meter = league.BudgetMeter(tmp_path / "spend.jsonl", 1, {"m": [1, 1]})
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unexpected_request)))
    bot = LLMOpponent("m", client=client, meter=meter)
    with pytest.raises(OSError, match="reservation sync failed"):
        bot.step(SimpleNamespace(state=dict))
    assert meter.cost == 0
    assert not (tmp_path / "usage.jsonl").exists()


def test_charges_are_flushed_and_exclusively_locked_at_sync(tmp_path, monkeypatch):
    spend = tmp_path / "spend.jsonl"
    usage = tmp_path / "usage.jsonl"
    synced = []

    def check_sync(fd):
        path = spend if os.path.samefile(fd, spend) else usage
        with path.open() as reader:
            assert os.path.sameopenfile(fd, reader.fileno())
            # An independent reader must see the new row but cannot take a shared lock yet.
            with pytest.raises(BlockingIOError):
                fcntl.flock(reader, fcntl.LOCK_SH | fcntl.LOCK_NB)
            rows = [json.loads(line) for line in reader]
            synced.append((path.name, [Decimal(row["charge"]) for row in rows]))
        os.fsync(fd)

    monkeypatch.setattr(league, "os", SimpleNamespace(fsync=check_sync))
    meter = league.BudgetMeter(spend, 1, {"m": [1, 1]})
    reserved = meter.reserve("m", 1_000_000, 0)
    assert synced == [("spend.jsonl", [1])]
    meter.record_actual("m", 250_000, 0, reserved_charge=reserved)
    assert synced[1:] == [
        ("spend.jsonl", [1, Decimal("-0.75")]),
        ("usage.jsonl", [Decimal("0.25")]),
    ]


@pytest.mark.parametrize(("failed_entry", "prompt_tokens", "remaining"), [
    pytest.param("actual_adjustment", 250_000, 500_000, id="refund-not-written"),
    pytest.param("actual", 250_000, 750_000, id="usage-failed-after-refund"),
    pytest.param("actual", 750_000, 250_000, id="usage-failed-after-overage"),
])
def test_resume_after_interrupted_settlement(tmp_path, monkeypatch, failed_entry, prompt_tokens, remaining):
    spend = tmp_path / "spend.jsonl"
    usage = tmp_path / "usage.jsonl"
    prices = {"m": [1, 1]}
    meter = league.BudgetMeter(spend, 1, prices)
    reserved = meter.reserve("m", 500_000, 0)
    append = league._append_charge

    def interrupt(stream, entry):
        if entry["kind"] == failed_entry:
            raise OSError("settlement write failed")
        append(stream, entry)

    with monkeypatch.context() as patch:
        patch.setattr(league, "_append_charge", interrupt)
        with pytest.raises(OSError, match="settlement write failed"):
            meter.record_actual("m", prompt_tokens, 0, reserved_charge=reserved)

    # Only a completed spend adjustment changes the budget, even if usage is missing.
    assert not usage.exists() or not usage.read_bytes()
    assert meter.actual_cost == 0
    assert meter.cost == 1 - Decimal(remaining) / 1_000_000
    resumed = league.BudgetMeter(spend, 1, prices)
    with pytest.raises(ValueError, match="budget"):
        resumed.reserve("m", remaining + 1, 0)
    assert resumed.reserve("m", remaining, 0) == 1 - meter.cost


def _end_turn_response(usage):
    end = SimpleNamespace(id="end", function=SimpleNamespace(name="end_turn", arguments="{}"))
    choice = SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[end]))
    return SimpleNamespace(choices=[choice], usage=usage)


@pytest.mark.parametrize(("cached", "reported", "byok", "expected"), [
    pytest.param(600, "0.007", False, Decimal("0.007"), id="provider-cost-wins"),
    pytest.param(600, "0.007", True, Decimal("0.0032"), id="byok-estimate"),
    pytest.param(600, "0", False, Decimal("0.0032"), id="zero-cost-estimate"),
    pytest.param(1500, "0", False, Decimal("0.002"), id="discount-capped-at-prompt"),
])
def test_cached_prompt_settlement_from_provider_extras(tmp_path, cached, reported, byok, expected):
    spend = tmp_path / "spend.jsonl"
    meter = league.BudgetMeter(spend, 1, {"m": [4, 10, 1]})

    def create(**kwargs):
        return _end_turn_response(SimpleNamespace(
            prompt_tokens=1000, completion_tokens=100,
            model_extra={"cost": reported, "is_byok": byok,
                         "prompt_tokens_details": {"cached_tokens": cached}},
        ))

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    bot = LLMOpponent("m", client=client, meter=meter)
    bot.step(SimpleNamespace(state=dict))

    # Preserve the provider's raw cache count even when only the prompt can be discounted.
    actual = json.loads((tmp_path / "usage.jsonl").read_text())
    assert actual["cached_tokens"] == bot.actual_cached_tokens == cached
    assert actual["provider_cost"] == reported
    assert Decimal(actual["charge"]) == meter.actual_cost == meter.cost == expected
    assert bot.actual_cost == pytest.approx(float(expected))
    assert sum(Decimal(json.loads(line)["charge"]) for line in spend.read_text().splitlines()) == expected


@pytest.mark.parametrize("usage, expected", [
    pytest.param(SimpleNamespace(prompt_tokens=1000, completion_tokens=100, cost="0.02"),
                 Decimal("0.02"), id="reported-cost"),
    pytest.param(SimpleNamespace(prompt_tokens=1000, completion_tokens=100),
                 Decimal("0.003"), id="token-estimate"),
    pytest.param(None, None, id="missing-usage-keeps-reservation"),
])
def test_transient_retries_share_one_reservation_and_settle_once(tmp_path, monkeypatch, usage, expected):
    monkeypatch.setattr("time.sleep", lambda _: None)
    spend = tmp_path / "spend.jsonl"
    actual = tmp_path / "usage.jsonl"
    meter = league.BudgetMeter(spend, 1, {"m": [2, 10]})
    attempts = []

    def create(**kwargs):
        # Each dispatch must see just the original reservation, not an interim settlement.
        attempts.append(json.loads(spend.read_text()))
        assert not actual.exists()
        if len(attempts) < 3:
            raise json.JSONDecodeError("incomplete response", "", 0)
        return _end_turn_response(usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    bot = LLMOpponent("m", client=client, meter=meter)
    bot.step(SimpleNamespace(state=dict))

    reservation = attempts[0]
    assert attempts == [reservation] * 3
    assert bot.request_count == 1
    reserved = Decimal(reservation["charge"])
    assert reserved > 0
    rows = [json.loads(line) for line in spend.read_text().splitlines()]
    if expected is None:
        expected = reserved
        assert rows == [reservation]
    else:
        original, adjustment = rows
        assert original == reservation
        assert adjustment["kind"] == "actual_adjustment"
        assert Decimal(adjustment["charge"]) == expected - reserved
    assert Decimal(json.loads(actual.read_text())["charge"]) == meter.actual_cost == meter.cost == expected


@pytest.mark.parametrize("status, message, prior_turns, attempts", [
    pytest.param(400, "maximum context length", 4, 2, id="second-rejection"),
    pytest.param(400, "maximum context length", 0, 1, id="nothing-to-trim"),
    pytest.param(400, "invalid tool schema", 4, 1, id="unrelated-bad-request"),
    pytest.param(403, "maximum context length", 4, 1, id="wrong-status"),
])
def test_context_retry_failure_keeps_only_final_reservation(tmp_path, status, message, prior_turns, attempts):
    class ProviderError(Exception):
        status_code = status

    spend = tmp_path / "spend.jsonl"
    meter = league.BudgetMeter(spend, 1, {"m": [2, 10]})
    requests = []

    def create(*, messages, **kwargs):
        requests.append(list(messages))
        raise ProviderError(f"{message} on attempt {len(requests)}")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    bot = LLMOpponent("m", client=client, meter=meter)
    for i in range(prior_turns):
        bot.messages.extend([{"role": "user", "content": f"turn {i}"}, {"role": "assistant", "content": "ok"}])

    with pytest.raises(ProviderError, match=f"on attempt {attempts}$"):
        bot.step(SimpleNamespace(state=dict))

    assert len(requests) == attempts
    assert bot.request_count == 0
    rows = [json.loads(line) for line in spend.read_text().splitlines()]
    usage = [json.loads(line) for line in (tmp_path / "usage.jsonl").read_text().splitlines()]
    if attempts == 2:
        assert len(requests[1]) < len(requests[0])
        assert requests[1][-1] == requests[0][-1]
        original, refund, final = rows
        assert refund["kind"] == "actual_adjustment"
        assert Decimal(refund["charge"]) == -Decimal(original["charge"])
        assert final["input_tokens"] < original["input_tokens"]
    else:
        final, = rows
    reserved = Decimal(final["charge"])
    assert reserved > 0
    assert [Decimal(row["charge"]) for row in usage] == [0] * (attempts - 1) + [reserved]
    assert meter.cost == meter.actual_cost == reserved


@pytest.mark.parametrize("fields", [
    pytest.param({"cost": "-0.01"}, id="negative"),
    pytest.param({"model_extra": {"cost": "NaN"}}, id="nan-in-extra"),
    pytest.param({"cost": "Infinity", "model_extra": {"is_byok": True}}, id="infinite-byok"),
])
def test_invalid_provider_cost_keeps_and_settles_original_reservation(tmp_path, fields):
    spend = tmp_path / "spend.jsonl"
    meter = league.BudgetMeter(spend, 1, {"m": [2, 10]})
    usage = SimpleNamespace(prompt_tokens=1000, completion_tokens=100, **fields)
    reservations = []

    def create(**kwargs):
        reservations.append(json.loads(spend.read_text()))
        return _end_turn_response(usage)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    bot = LLMOpponent("m", client=client, meter=meter, match_id="match-1", player=1)
    with pytest.raises(ValueError, match="invalid reported cost"):
        bot.step(SimpleNamespace(state=dict))

    # No retry or refund: the request was dispatched but its cost is untrusted.
    assert reservations == [json.loads(spend.read_text())]
    reserved = Decimal(reservations[0]["charge"])
    assert reserved > 0
    actual = json.loads((tmp_path / "usage.jsonl").read_text())
    assert (actual["match_id"], actual["player"]) == ("match-1", 1)
    assert Decimal(actual["charge"]) == meter.actual_cost == meter.cost == reserved
