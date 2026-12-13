"""SH-USAGE-DUP: a refunded context-retry reservation must not reach usage.jsonl twice."""
from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from env.opponents import LLMOpponent
from eval.league import BudgetMeter


class _Game:
    def state(self):
        return {"tick": 100, "gold": 500, "units": []}

    def _call(self, name, **kwargs):
        return {"ok": True}


class _ContextError(Exception):
    status_code = 400

    def __init__(self):
        super().__init__("This model's maximum context length is 131072 tokens.")


def _ok():
    call = SimpleNamespace(id="c1", function=SimpleNamespace(name="end_turn", arguments="{}"))
    msg = SimpleNamespace(content="", tool_calls=[call], model_extra={})
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, cost=None,
                            prompt_tokens_details=None, model_extra={})
    return SimpleNamespace(id="gen", choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")], usage=usage)


class _Client:
    """Raises a context-length error on the listed call numbers, otherwise succeeds."""
    def __init__(self, fail_on=()):
        self.calls = 0
        self.fail_on = set(fail_on)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls += 1
        if self.calls in self.fail_on:
            raise _ContextError()
        return _ok()


class _HookMeter(BudgetMeter):
    """A real BudgetMeter that runs `after_refund` once, right after a $0 refund settles."""
    after_refund = None

    def record_actual(self, model, prompt_tokens, completion_tokens, cost=None, **kwargs):
        charge = super().record_actual(model, prompt_tokens, completion_tokens, cost=cost, **kwargs)
        if cost == 0 and not prompt_tokens and self.after_refund is not None:
            hook, self.after_refund = self.after_refund, None
            hook()
        return charge


def _total(path):
    return sum((Decimal(json.loads(l)["charge"]) for l in path.read_text().splitlines() if l.strip()), Decimal(0))


def test_denied_context_retry_does_not_record_refunded_reservation_again(tmp_path):
    reservation = Decimal(12288) / Decimal(1_000_000)  # output rate 1, input free
    one_response = Decimal(20) / Decimal(1_000_000)
    meter = _HookMeter(tmp_path / "spend.jsonl", budget=reservation + one_response, prices={"m": [0, 1]})
    a = LLMOpponent("m", client=_Client(fail_on={2}), meter=meter)
    b = LLMOpponent("m", client=_Client(), meter=meter)

    a.step(_Game())  # A settles its first response.
    # After A refunds its whole reservation, B takes the freed capacity.
    meter.after_refund = lambda: b.step(_Game())
    with pytest.raises(ValueError, match="budget exceeded"):
        a.step(_Game())  # A's smaller-context retry is denied.

    spend = _total(tmp_path / "spend.jsonl")
    usage = _total(tmp_path / "usage.jsonl")
    assert spend == 2 * one_response
    assert usage == spend
    assert a.actual_cost + b.actual_cost == float(spend)
    rows = [json.loads(l) for l in (tmp_path / "usage.jsonl").read_text().splitlines()]
    assert not any(Decimal(r["charge"]) == reservation for r in rows)


def test_successful_context_retry_records_real_usage_once(tmp_path):
    meter = BudgetMeter(tmp_path / "spend.jsonl", budget=10, prices={"m": [0, 1]})
    opp = LLMOpponent("m", client=_Client(fail_on={2}), meter=meter)
    opp.step(_Game())
    opp.step(_Game())  # context error, trim, retry succeeds

    rows = [json.loads(l) for l in (tmp_path / "usage.jsonl").read_text().splitlines()]
    real = [r for r in rows if r["prompt_tokens"]]
    assert len(real) == 2  # one per step, the retry recorded once
    assert _total(tmp_path / "usage.jsonl") == _total(tmp_path / "spend.jsonl") == Decimal(40) / Decimal(1_000_000)


class _RaiseAfterWriteMeter(BudgetMeter):
    """A real BudgetMeter whose matching record_actual appends its rows, then raises once (e.g. fsync)."""
    def __init__(self, *args, fail_when, **kwargs):
        super().__init__(*args, **kwargs)
        self.fail_when = fail_when

    def record_actual(self, model, prompt_tokens, completion_tokens, cost=None, **kwargs):
        charge = super().record_actual(model, prompt_tokens, completion_tokens, cost=cost, **kwargs)
        if self.fail_when is not None and self.fail_when(prompt_tokens, cost):
            self.fail_when = None
            raise OSError("fsync failed after flush")
        return charge


def _assert_no_duplicate(tmp_path):
    rows = [json.loads(l) for l in (tmp_path / "usage.jsonl").read_text().splitlines()]
    reservation = Decimal(12288) / Decimal(1_000_000)
    assert not any(Decimal(r["charge"]) == reservation for r in rows)
    assert _total(tmp_path / "usage.jsonl") == _total(tmp_path / "spend.jsonl")


def test_refund_write_raising_after_append_is_not_settled_again(tmp_path):
    meter = _RaiseAfterWriteMeter(tmp_path / "spend.jsonl", budget=10, prices={"m": [0, 1]},
                                  fail_when=lambda prompt, cost: cost == 0 and not prompt)
    opp = LLMOpponent("m", client=_Client(fail_on={2}), meter=meter)
    opp.step(_Game())
    with pytest.raises(OSError):
        opp.step(_Game())  # context error -> refund appends, then its write raises
    _assert_no_duplicate(tmp_path)
    assert _total(tmp_path / "spend.jsonl") == Decimal(20) / Decimal(1_000_000)


def test_settlement_write_raising_after_append_is_not_settled_again(tmp_path):
    meter = _RaiseAfterWriteMeter(tmp_path / "spend.jsonl", budget=10, prices={"m": [0, 1]},
                                  fail_when=lambda prompt, cost: bool(prompt))
    opp = LLMOpponent("m", client=_Client(), meter=meter)
    with pytest.raises(OSError):
        opp.step(_Game())  # settlement appends, then its write raises
    _assert_no_duplicate(tmp_path)
    assert _total(tmp_path / "spend.jsonl") == Decimal(20) / Decimal(1_000_000)
