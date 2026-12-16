from decimal import Decimal
import json

from eval.league import BudgetMeter
from env.opponents import LLMOpponent


def test_cached_input_price_and_attribution(tmp_path):
    meter = BudgetMeter(tmp_path / "spend.jsonl", 100, {"model": (10, 20, 2)})
    context = {"match_id": "m", "player": 1, "slice": 2, "round": 1, "ts": "2026-01-01T00:00:00+00:00"}
    reservation = meter.reserve("model", 100, 10, **context)
    charge = meter.record_actual("model", 100, 10, cached_tokens=50, reserved_charge=reservation, **context)
    assert charge == Decimal("0.0008")
    assert all(json.loads(line)["match_id"] == "m" for line in (tmp_path / "spend.jsonl").read_text().splitlines())
    assert json.loads((tmp_path / "usage.jsonl").read_text())["player"] == 1


def test_reservation_is_input_bound_multiplier():
    opponent = LLMOpponent("model", client=object())
    assert opponent._reservation_bound([]) == int(opponent._input_bound([]) * 1.5)


def test_forfeit_outcome_is_scored_and_marked_unsigned(tmp_path, monkeypatch):
    import eval.league as league

    def runner(row, path, **kwargs):
        return {"status": "forfeit", "winner": 2, "forfeit_player": 1}, "key"

    monkeypatch.setattr(league, "run_match", runner)
    monkeypatch.setattr(league, "verify", lambda path, key: {"valid": True, "outcome": None})
    row = {"match_id": "m", "unit_id": "u", "p1": "a", "p2": "b"}
    result = json.loads(league.run_league([row], tmp_path, runner).read_text())
    assert result["outcome"] == {"winner": 2, "reason": "forfeit", "player": 1}
    assert result["outcome_signed"] is False
    from eval.ratings import rate
    stats = rate([result], anchor="a", resamples=1000)["players"]
    assert stats["a"]["losses"] == 1
    assert stats["b"]["wins"] == 1


def test_missing_choice_and_nonretryable_errors_settle_reservations(tmp_path):
    import types
    import pytest

    class Game:
        def state(self):
            return {"tick": 7}

    for case in ("empty", "error", "prepare"):
        meter = BudgetMeter(tmp_path / (case + ".jsonl"), 100, {"model": (10, 20)})
        def create(**kwargs):
            if case == "error":
                raise RuntimeError("provider error")
            return types.SimpleNamespace(usage=None, choices=[])
        client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
        opponent = LLMOpponent("model", client=client, meter=meter, match_id=case)
        if case == "prepare":
            def fail(tools):
                raise RuntimeError("prepare error")
            opponent._prepare_request = fail
        with pytest.raises((ValueError, RuntimeError)):
            opponent.step(Game())
        rows = [json.loads(line) for line in (tmp_path / "usage.jsonl").read_text().splitlines()]
        assert sum(row["match_id"] == case for row in rows) == 1
        assert rows[-1]["tick"] == 7


def test_setup_failure_exports_log_and_closes_opened_clients(tmp_path, monkeypatch):
    import pytest
    import env.container
    import eval.league as league

    closed = []
    class Client:
        def close(self):
            closed.append(True)
    class Container:
        log_key = "key"
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def client(self, player):
            if player == 2:
                raise RuntimeError("client setup")
            return Client()
        def logs(self, directory):
            ( __import__("pathlib").Path(directory) / "log.jsonl").write_text("signed")
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True})
    row = {"match_id": "m", "scenario": "s", "seed": 1, "p1": "nop", "p2": "nop"}
    with pytest.raises(RuntimeError, match="client setup"):
        league.run_match(row, tmp_path / "m.jsonl")
    assert (tmp_path / "m.error.jsonl").read_text() == "signed"
    assert closed == [True]


def test_run_match_keeps_its_log_key_private(tmp_path, monkeypatch):
    import os
    import stat
    import pytest
    import env.container
    import eval.league as league
    from eval.clips import read_key

    class Container:
        log_key = "a1" * 32
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, player): raise RuntimeError("client setup")
        def logs(self, directory): (__import__("pathlib").Path(directory) / "log.jsonl").write_text("signed")
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    monkeypatch.setattr(league, "verify", lambda *args: {"valid": True})
    row = {"match_id": "llm%3Aa%2Fm-5.5-vs-nop-s1-1", "scenario": "s", "seed": 1, "p1": "nop", "p2": "nop"}
    with pytest.raises(RuntimeError, match="client setup"):  # an error log is kept, and so is its key
        league.run_match(row, tmp_path / (row["match_id"] + ".jsonl"))
    key = tmp_path / "keys" / (row["match_id"] + ".key")
    assert read_key(key) == Container.log_key.encode()
    assert stat.S_IMODE(key.stat().st_mode) == 0o600 and stat.S_IMODE(key.parent.stat().st_mode) == 0o700
    assert os.listdir(key.parent) == [key.name]  # no temporary file left
    league.save_key(tmp_path / (row["match_id"] + ".jsonl"), "b2" * 32)  # a retry never replaces a key: it is set aside
    assert read_key(key) == b"b2" * 32
    assert read_key(key.with_name(row["match_id"] + ".attempt-1.key")) == Container.log_key.encode()
    os.chmod(key.parent, 0o755)
    with pytest.raises(RuntimeError, match="private directory"):
        league.save_key(tmp_path / "m.jsonl", "c3" * 32)


def test_a_failed_retry_keeps_the_earlier_log_and_key_verifying_together(tmp_path, monkeypatch):
    """A budget-stopped match's signed log and key survive a retry that fails before play, under attempt names."""
    import pytest
    import env.container
    import eval.league as league
    from bridge.referee import Log
    from eval.clips import read_key
    from eval.verify import verify

    match = "llm%3Aa%2Fm-5.5-vs-nop-s1-1"
    log_path = tmp_path / (match + ".jsonl")
    log = Log(log_path, b"a1" * 32)
    log.write("start", scenario={"save": "m"}, scenario_name="s", scenario_sha256="x", seed=1, tick=0)
    log.close()
    league.save_key(log_path, "a1" * 32)
    assert verify(log_path, b"a1" * 32)["valid"]
    original = log_path.read_bytes()

    class Container:
        log_key = "b2" * 32
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, player): raise RuntimeError("client setup")
        def logs(self, directory): pass  # the failed retry exports no log
    monkeypatch.setattr(env.container, "BridgeContainer", Container)
    row = {"match_id": match, "scenario": "s", "seed": 1, "p1": "nop", "p2": "nop"}
    with pytest.raises(RuntimeError, match="client setup"):
        league.run_match(row, log_path)
    aside = tmp_path / (match + ".attempt-1.jsonl")
    assert aside.read_bytes() == original and not log_path.exists()
    assert verify(aside, read_key(tmp_path / "keys" / (match + ".attempt-1.key")))["valid"]
    assert read_key(tmp_path / "keys" / (match + ".key")) == b"b2" * 32
    # A second retry takes the next free attempt name; nothing is ever replaced.
    league.save_key(log_path, "c3" * 32)
    assert read_key(tmp_path / "keys" / (match + ".attempt-2.key")) == b"b2" * 32
    assert verify(aside, read_key(tmp_path / "keys" / (match + ".attempt-1.key")))["valid"]
    assert sorted(p.name for p in (tmp_path / "keys").iterdir()) == sorted(
        [match + ".key", match + ".attempt-1.key", match + ".attempt-2.key"])


def test_a_failed_container_launch_never_prints_the_log_key(tmp_path, monkeypatch):
    """A nonzero docker run raises CalledProcessError, whose message is the command: the key must not be in it."""
    import os
    import subprocess
    import traceback
    import pytest
    import env.container
    import eval.league as league

    key = "d4" * 32
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\nprintenv BENCH_LOG_KEY > "{tmp_path}/received"\necho "docker: launch failed" >&2\nexit 125\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(subprocess.CalledProcessError) as caught:
        env.container.BridgeContainer(scenario="s", seed=1, log_key=key).start()
    assert key not in "".join(traceback.format_exception(caught.value))
    assert (tmp_path / "received").read_text().strip() == key  # the container still gets it, through the environment

    # The league path: run_match's own traceback, with its default (random) key.
    monkeypatch.delenv("BENCH_LOG_KEY", raising=False)
    made = []
    real = env.container.BridgeContainer
    monkeypatch.setattr(env.container, "BridgeContainer", lambda **kw: made.append(real(**kw)) or made[-1])
    row = {"match_id": "m-s1-1", "scenario": "s", "seed": 1, "p1": "nop", "p2": "nop"}
    with pytest.raises(subprocess.CalledProcessError) as caught:
        league.run_match(row, tmp_path / "m-s1-1.jsonl")
    assert made and made[0].log_key not in "".join(traceback.format_exception(caught.value))
