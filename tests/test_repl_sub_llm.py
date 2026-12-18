import json
from decimal import Decimal
from types import SimpleNamespace as Obj

import pytest

from eval.league import BudgetMeter
from repl.runtime import REPLSession
from repl.sub_llm import SubLLM


class Client:
    def __init__(self):
        self.chat = Obj(completions=self)
        self.calls = []
        self.usage = Obj(prompt_tokens=10, completion_tokens=5)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return Obj(usage=self.usage, choices=[Obj(message=Obj(content="reply"))])


@pytest.fixture
def meter(tmp_path):
    return BudgetMeter(tmp_path / "spend.jsonl", 1, {"seat": (1, 2), "sub": (2, 4, 1)})


def test_depth_one_and_caps(meter):
    client = Client()
    tool = SubLLM(client, "seat", meter=meter)
    assert tool.llm_query("x" * 32000) == "reply"
    tool.llm_query("small", max_output_tokens=-1)
    tool.llm_query("large", max_output_tokens=5000)
    assert [c["max_completion_tokens"] for c in client.calls] == [1024, 1, 4096]
    assert all(c["tools"] is None and c["model"] == "seat" for c in client.calls)
    assert client.calls[1]["messages"] == [{"role": "user", "content": "small"}]
    assert tool.sub_llm_calls == 3 and tool.max_sub_llm_calls == 32
    assert tool.sub_llm_prompt_tokens == 30 and tool.sub_llm_completion_tokens == 15
    assert tool.sub_llm_cost == pytest.approx(0.00006)
    assert meter.actual_cost == meter.cost == Decimal("0.00006")


def test_sub_model_cache_and_reported_cost(meter):
    client = Client()
    tool = SubLLM(client, "seat", meter=meter, sub_model="sub")
    client.usage.model_extra = {"prompt_tokens_details": {"cached_tokens": 5}}
    tool.llm_query("one")
    assert meter.cost == Decimal("0.000035")
    client.usage.model_extra = {"cost": "0.003"}
    tool.llm_query("two")
    assert all(c["model"] == "sub" for c in client.calls)
    assert meter.cost == Decimal("0.003035")
    assert tool.sub_llm_cost == pytest.approx(float(meter.cost))


def test_caps_inside_repl(meter):
    client = Client()
    tool = SubLLM(client, "seat", meter=meter, max_sub_llm_calls=1)
    with REPLSession({"llm_query": tool.llm_query}, sandbox="subprocess") as s:
        assert "32,000" in s.exec("x='hello'; llm_query('a'*32001)").stderr
        assert s.exec("answer=llm_query(x)").ok
        assert "max_sub_llm_calls" in s.exec("llm_query(x)").stderr
        assert s.exec("print(answer)").stdout == "reply\n"
    assert len(client.calls) == tool.sub_llm_calls == 1


@pytest.mark.parametrize("model,error", [("seat", "budget exceeded"), ("unknown", "pricing")])
def test_fail_closed(meter, model, error):
    meter.reserve("seat", 999999, 0)
    client = Client()
    tool = SubLLM(client, "seat", meter=meter, sub_model=model)
    with pytest.raises(ValueError, match=error):
        tool.llm_query("hello")
    assert not client.calls and not tool.sub_llm_calls
    assert meter.cost == Decimal("0.999999")


@pytest.mark.parametrize("failure", [True, False])
def test_reserve_before_dispatch_and_keep_unknown_charge(meter, failure):
    client = Client()

    def create(**kwargs):
        reservation = json.loads(meter.path.read_text())
        assert reservation["input_tokens"] >= 4 * 32000
        assert reservation["output_tokens"] == 1024
        if failure:
            raise ConnectionError
        return Obj(choices=[Obj(message=Obj(content="ok"))])

    client.create = create
    tool = SubLLM(client, "seat", meter=meter)
    if failure:
        with pytest.raises(ConnectionError):
            tool.llm_query("😀" * 32000)
    else:
        assert tool.llm_query("😀" * 32000) == "ok"
    assert tool.sub_llm_calls == 1
    assert meter.cost == meter.actual_cost > 0
    assert tool.sub_llm_cost == float(meter.cost)
    usage = json.loads((meter.path.parent / "usage.jsonl").read_text())
    assert usage["cost_basis"] == "uncertain" and "provider_cost" not in usage
    assert usage["charge"] == json.loads(meter.path.read_text())["charge"]


@pytest.mark.parametrize("status,released", [(400, True), (429, True), (408, False), (503, False)])
def test_failed_request_settlement(meter, status, released):
    client = Client()

    def reject(**kwargs):
        exc = RuntimeError()
        exc.status_code = status
        raise exc

    client.create = reject
    with pytest.raises(RuntimeError):
        SubLLM(client, "seat", meter=meter).llm_query("hello")
    assert meter.cost == meter.actual_cost
    assert (meter.cost == 0) == released
    usage = json.loads((meter.path.parent / "usage.jsonl").read_text())
    assert usage["cost_basis"] == ("rejected" if released else "uncertain")
    assert "provider_cost" not in usage


def test_reported_cost_without_counts(meter):
    client = Client()
    client.usage = Obj(cost="0.012")
    SubLLM(client, "seat", meter=meter).llm_query("hello")
    assert meter.cost == meter.actual_cost == Decimal("0.012")
    assert json.loads((meter.path.parent / "usage.jsonl").read_text())["provider_cost"] == "0.012"


@pytest.mark.parametrize("operation", ["reserve", "record_actual"])
def test_ledger_errors_escape_worker(meter, monkeypatch, operation):
    from repl.runtime import MeterError

    def fail(*args, **kwargs):
        raise OSError("ledger failed")

    monkeypatch.setattr(meter, operation, fail)
    tool = SubLLM(Client(), "seat", meter=meter)
    with REPLSession({"query": tool.llm_query}, sandbox="subprocess") as s:
        with pytest.raises(MeterError) as exc:
            s.exec("query('hello')")
        assert isinstance(exc.value.__cause__, OSError)
        assert s.worker is None


def test_shutdown_waits_for_subcall_settlement(meter):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    entered, release = Event(), Event()
    client = Client()
    create = client.create

    def block(**kwargs):
        entered.set()
        assert release.wait(5)
        return create(**kwargs)

    client.create = block
    tool = SubLLM(client, "seat", meter=meter)
    with REPLSession({"query": tool.llm_query}, sandbox="subprocess", rpc_timeout_s=.01) as s:
        with ThreadPoolExecutor(2) as pool:
            run = pool.submit(s.exec, "query('hello')")
            assert entered.wait(5)
            close = pool.submit(s.close)
            try:
                with pytest.raises(TimeoutError):
                    close.result(timeout=.1)
            finally:
                release.set()
            close.result(timeout=5)
            assert "timeout" in run.result().stderr
            assert meter.cost == meter.actual_cost == Decimal("0.00002")
