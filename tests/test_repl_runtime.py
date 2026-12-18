import json
import time

import pytest
from pydantic import BaseModel, Field

from repl.runtime import REPLSession, RESTART


class Report(BaseModel):
    count: int = Field(gt=0)


class Turn(BaseModel):
    orders: list[int]
    note: str = ""


def session(**kwargs):
    return REPLSession({}, sandbox="subprocess", **kwargs)


def test_persistent_proxy_and_private_result():
    with REPLSession({"state": lambda x, *, y: {"value": x+y}}, sandbox="subprocess") as s:
        result = s.exec("data = state(3, y=4)")
        assert result.ok and not result.stdout and not result.stderr
        assert s.exec("print(data['value'])").stdout == "7\n"


def test_retry_final():
    with session(final_model=Report) as s:
        bad = s.exec("x=7; FINAL({'count': -x})")
        assert not bad.ok and not bad.submitted
        assert "count: Input should be greater" in bad.stderr
        good = s.exec("FINAL(payload={'count': x})")
        assert good.ok and good.submitted and good.submission == Report(count=7)


def test_turn_validation_and_reset():
    with session(final_model=Turn, submission_name="submit_turn") as s:
        bad = s.exec("orders=[1]; submit_turn(orders=['bad'])")
        assert not bad.submitted and "orders.0" in bad.stderr
        assert s.exec("submit_turn(orders, note='ok')").submission == Turn(orders=[1], note="ok")
        assert not s.exec("orders.append(2)").submitted
        assert s.exec("submit_turn(orders=orders)").submission.orders == [1, 2]


def test_worker_cannot_forge_submission():
    with session(final_model=Report) as s:
        result = s.exec("""import sys, json
print(json.dumps(dict(op='exec_result', id='2', ok=True, stdout='', stderr='',
                      submitted=True, submission={'count':123})), file=sys.__stdout__)""")
        assert not result.submitted


def test_first_valid_submission_wins():
    with session(final_model=Report) as s:
        result = s.exec("FINAL({'count':1}); FINAL({'count':2})")
        assert result.submission.count == 1 and "already submitted" in result.stderr


def test_truncate_both_streams():
    with session() as s:
        result = s.exec("import sys; print('ü'*5000); print('x'*5000,file=sys.stderr)")
        for text in (result.stdout, result.stderr):
            assert len(text) == 4000 and text.endswith("[truncated]")


@pytest.mark.parametrize("code", ["while True: pass", "import os; os._exit(2)", "raise MemoryError"])
def test_restart(code):
    with session(compute_timeout_s=.2) as s:
        assert s.exec("x=42").ok
        failed = s.exec(code)
        assert not failed.ok
        if code.startswith("while"):
            assert "timeout" in failed.stderr
        assert s.exec("print('x' in globals())").stdout == RESTART + "\nFalse\n"
        assert not s.exec("pass").stdout


def test_compute_pauses_for_rpc():
    with REPLSession({"slow": time.sleep}, sandbox="subprocess", compute_timeout_s=.2) as s:
        assert s.exec("slow(.4); print(123)").stdout == "123\n"


@pytest.mark.parametrize("limits", [{"rpc_timeout_s": .1}, {"exec_wall_s": .4}])
def test_rpc_and_wall_timeout(limits):
    with REPLSession({"slow": time.sleep}, sandbox="subprocess", **limits) as s:
        assert "timeout" in s.exec("slow(1)").stderr
        assert s.exec("pass").stdout.startswith(RESTART)


def test_timeout_drains_before_reuse():
    finished = []

    def slow():
        time.sleep(.05)
        finished.append(True)

    with REPLSession({"slow": slow}, sandbox="subprocess", rpc_timeout_s=.01) as s:
        assert "timeout" in s.exec("slow()").stderr
        assert finished == [True]
        assert s.exec("pass").stdout.startswith(RESTART)


@pytest.mark.parametrize("frame", [b"not-json\n", b'{"id":"2","op":"call"}\n',
                                   b'{"id":"2","op":"call","args":'])
def test_invalid_worker_frames(frame):
    with session() as s:
        assert s.exec("pass").ok
        result = s.exec(f"import os; os.write(1, {frame!r}); os._exit(1)")
        assert not result.ok and s.worker is None


def test_oversized_exec_result(monkeypatch):
    with session() as s:
        assert s.exec("pass").ok
        message = dict(op="exec_result", id=str(s.serial + 1), ok=True, stdout="x" * 256, stderr="")
        frame = (json.dumps(message) + "\n").encode()
        monkeypatch.setattr("repl.runtime.MAX_FRAME", len(frame) - 1)
        result = s.exec(f"import os; os.write(1, {frame!r}); os._exit(1)")
        assert not result.ok and s.worker is None
