"""Concurrent result collection with synthetic signed episodes only."""

from concurrent.futures import Future
import json
import threading

import pytest

from bridge.referee import Log
from eval import league
from eval.ratings import paired_sign_test
from eval.verify import read_log, verify


class ProviderFailure(Exception):
    status_code = 500


def finish(row, path):
    key = b"fixture"
    outcome = {"winner": 1, "reason": "lord dead"}
    log = Log(path, key)
    try:
        log.write("start", scenario={}, seed=row["seed"], tick=0,
                  scenario_name="fixture", scenario_sha256="fixture")
        log.write("slice", slice=0, tick=1, match_over=outcome, fingerprint="fixture")
        log.write("match_end", tick=1, outcome=outcome)
    finally:
        log.close()
    return {"status": "finished", "winner": 1}, key


def outputs(directory):
    """Directory contents apart from the runner's ownership lock."""
    return [p for p in directory.iterdir() if p.name != ".league.lock"]


@pytest.mark.parametrize("keep_going", [False, True])
def test_error_before_two_successes_drains_workers_and_preserves_resume(tmp_path, monkeypatch, keep_going):
    rows = league.schedule(["a", "b"], [1, 2])
    started = threading.Barrier(3, timeout=5)
    observed = threading.Event()
    failure = ProviderFailure("private provider response")
    failure.match_usage = {"requests": 7, "cost": 1, "actual_cost": .5,
                           "winner": 2, "status": "finished", "detail": "private body"}
    original = Future.result

    # Release the successful workers only after the collector sees the error.
    def result(future, *args, **kwargs):
        try:
            return original(future, *args, **kwargs)
        except ProviderFailure:
            observed.set()
            raise

    monkeypatch.setattr(Future, "result", result)
    calls = []

    def runner(row, path):
        calls.append(row["match_id"])
        if row != rows[3]:
            started.wait()
        if row == rows[1]:
            raise failure
        assert observed.wait(5)
        return finish(row, path)

    if keep_going:
        league.run_league(rows, tmp_path, runner, jobs=3, continue_on_error=True)
    else:
        with pytest.raises(ProviderFailure) as raised:
            league.run_league(rows, tmp_path, runner, jobs=3)
        assert raised.value is failure

    path = tmp_path / "results.jsonl"
    prior = path.read_bytes()
    assert b"private" not in prior
    saved = read_log(path)
    assert len(saved) == (4 if keep_going else 3)
    assert sorted(calls) == sorted(r["match_id"] for r in rows[:len(saved)])
    assert saved[0] == dict(rows[1], status="error", error="ProviderError HTTP 500",
                            winner=None, outcome=None, requests=7, cost=1, actual_cost=.5)
    for r in saved[1:]:
        assert r["status"] == "finished"
        assert verify(tmp_path / (r["match_id"] + ".jsonl"), b"fixture")["outcome"] == r["outcome"]
    assert paired_sign_test(saved, "a", "b")["ties"] == int(keep_going)

    league.run_league(rows, tmp_path, runner, jobs=3)
    assert path.read_bytes().startswith(prior)
    assert sorted(calls) == sorted(r["match_id"] for r in rows)
    assert len(read_log(path)) == 4


def test_multiple_failures_are_recorded_even_when_aborting(tmp_path):
    rows = league.schedule(["a", "b"], [1, 2])[:3]
    together = threading.Barrier(3, timeout=5)

    def runner(row, path):
        together.wait()
        if row != rows[2]:
            raise RuntimeError("private")
        return finish(row, path)

    with pytest.raises(RuntimeError, match="private"):
        league.run_league(rows, tmp_path, runner, jobs=3)
    saved = read_log(tmp_path / "results.jsonl")
    assert {r["match_id"] for r in saved if r["status"] == "error"} == {r["match_id"] for r in rows[:2]}
    assert [r["match_id"] for r in saved if r["status"] == "finished"] == [rows[2]["match_id"]]


def test_serialization_failure_does_not_discard_verified_sibling(tmp_path):
    rows = league.schedule(["a", "b"], [1])

    def runner(row, path):
        result, key = finish(row, path)
        if row == rows[0]:
            result["unserializable"] = object()
        return result, key

    with pytest.raises(TypeError):
        league.run_league(rows, tmp_path, runner, jobs=2)
    saved = {r["match_id"]: r for r in read_log(tmp_path / "results.jsonl")}
    assert saved[rows[0]["match_id"]]["error"] == "TypeError"
    assert saved[rows[1]["match_id"]]["status"] == "finished"


@pytest.mark.parametrize("suffix", [
    ".started", ".inflight", ".error.jsonl", ".jsonl", ".p1.messages.jsonl", ".p2.messages.jsonl",
])
def test_orphan_blocks_whole_batch_before_dispatch(tmp_path, suffix):
    rows = league.schedule(["a", "b"], [1])
    artifact = tmp_path / (rows[-1]["match_id"] + suffix)
    artifact.write_bytes(b"preserve")
    with pytest.raises(RuntimeError, match="unresolved match attempt"):
        league.run_league(rows, tmp_path, finish, jobs=2, continue_on_error=True)
    assert outputs(tmp_path) == [artifact]
    assert artifact.read_bytes() == b"preserve"


def test_interruption_before_episode_export_blocks_retry(tmp_path):
    rows = league.schedule(["a", "b"], [1])

    def interrupted(row, path):
        assert path.with_suffix(".inflight").exists()
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        league.run_league(rows, tmp_path, interrupted)
    with pytest.raises(RuntimeError, match="unresolved match attempt"):
        league.run_league(rows, tmp_path, finish)
    assert not (tmp_path / "results.jsonl").exists()


def test_uncommitted_budget_retry_is_quarantined(tmp_path, monkeypatch):
    rows = league.schedule(["a", "b"], [1])[:1]
    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": None})

    def stopped(row, path):
        return {"status": "unfinished", "unfinished_reason": "budget"}, b"fixture"

    results = league.run_league(rows, tmp_path, stopped)
    assert not list(tmp_path.glob("*.inflight"))
    assert read_log(results)[0]["status"] == "budget_stopped"
    marker = tmp_path / (rows[0]["match_id"] + ".inflight")
    marker.touch()
    prior = results.read_bytes()
    with pytest.raises(RuntimeError, match="unresolved match attempt"):
        league.run_league(rows, tmp_path, stopped)
    assert marker.exists() and results.read_bytes() == prior


def test_duplicate_pending_id_is_rejected_before_any_start(tmp_path):
    rows = league.schedule(["a", "b"], [1])
    with pytest.raises(ValueError, match="duplicate"):
        league.run_league(rows + rows[:1], tmp_path, finish, jobs=3)
    assert not outputs(tmp_path)


def test_marker_collision_during_admission_still_drains_submitted_work(tmp_path, monkeypatch):
    rows = league.schedule(["a", "b"], [1])
    original = type(tmp_path).touch
    marker = tmp_path / (rows[1]["match_id"] + ".inflight")

    def collide(path, *args, **kwargs):
        if path == marker:
            path.write_bytes(b"another owner")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "touch", collide)
    with pytest.raises(FileExistsError):
        league.run_league(rows, tmp_path, finish, jobs=2, continue_on_error=True)
    assert marker.read_bytes() == b"another owner"
    assert [r["match_id"] for r in read_log(tmp_path / "results.jsonl")] == [rows[0]["match_id"]]
    assert not (tmp_path / (rows[1]["match_id"] + ".jsonl")).exists()


def test_resume_separates_complete_row_without_final_newline(tmp_path):
    rows = league.schedule(["a", "b"], [1])
    path = league.run_league(rows[:1], tmp_path, finish)
    prior = path.read_bytes().rstrip(b"\n")
    path.write_bytes(prior)
    league.run_league(rows, tmp_path, finish)
    assert path.read_bytes().startswith(prior + b"\n")
    assert [r["match_id"] for r in read_log(path)] == [r["match_id"] for r in rows]


def test_torn_result_blocks_dispatch_even_with_continue_on_error(tmp_path):
    path = tmp_path / "results.jsonl"
    prior = b'{"match_id":"unfinished'
    path.write_bytes(prior)
    with pytest.raises(json.JSONDecodeError):
        league.run_league(league.schedule(["a", "b"], [1]), tmp_path, finish, continue_on_error=True)
    assert outputs(tmp_path) == [path]
    assert path.read_bytes() == prior


@pytest.mark.parametrize("ids", [["spend"], ["SPEND"], ["Results"], ["usage"], ["m", "M.error"], ["m", "m.p2.messages"]])
def test_match_outputs_cannot_alias_ledgers_or_each_other(tmp_path, ids):
    rows = [dict(match_id=i, p1="a", p2="b", seed=1) for i in ids]
    with pytest.raises(ValueError, match="collides"):
        league.run_league(rows, tmp_path, finish)
    assert not outputs(tmp_path)


def test_budget_retry_refuses_linked_destination(tmp_path, monkeypatch):
    rows = league.schedule(["a", "b"], [1])[:1]
    monkeypatch.setattr(league, "verify", lambda *_: {"valid": True, "outcome": None})

    def stopped(row, path):
        return {"status": "unfinished", "unfinished_reason": "budget"}, b"fixture"

    league.run_league(rows, tmp_path, stopped)
    target = tmp_path / "elsewhere"
    target.write_bytes(b"preserve")
    (tmp_path / (rows[0]["match_id"] + ".p1.messages.jsonl")).symlink_to(target)
    with pytest.raises(RuntimeError, match="linked"):
        league.run_league(rows, tmp_path, stopped)
    assert target.read_bytes() == b"preserve"


@pytest.mark.parametrize("keep_going", [False, True])
def test_failure_during_sibling_sync_blocks_admission(tmp_path, monkeypatch, keep_going):
    rows = league.schedule(["a", "b"], [1, 2])[:3]
    release, failed = threading.Event(), threading.Event()
    set_exception = Future.set_exception

    def record(future, exc):
        set_exception(future, exc)
        if isinstance(exc, ProviderFailure):
            failed.set()

    monkeypatch.setattr(Future, "set_exception", record)
    append = league._append_line

    # B fails while the collector is still syncing A.
    def sync(stream, line):
        if json.loads(line)["match_id"] == rows[0]["match_id"]:
            release.set()
            assert failed.wait(5)
        append(stream, line)

    monkeypatch.setattr(league, "_append_line", sync)
    calls = []

    def runner(row, path):
        calls.append(row["match_id"])
        if row == rows[1]:
            assert release.wait(5)
            raise ProviderFailure("private")
        return finish(row, path)

    if keep_going:
        league.run_league(rows, tmp_path, runner, jobs=2, continue_on_error=True)
        assert sorted(calls) == sorted(r["match_id"] for r in rows)
    else:
        with pytest.raises(ProviderFailure):
            league.run_league(rows, tmp_path, runner, jobs=2)
        assert sorted(calls) == sorted(r["match_id"] for r in rows[:2])
    assert len(read_log(tmp_path / "results.jsonl")) == len(calls)


def test_hostile_exception_metadata_keeps_sibling_rows(tmp_path):
    rows = league.schedule(["a", "b"], [1])

    class Hostile(Exception):
        @property
        def status_code(self):
            raise RuntimeError("private")

    failure = type("private_account_name", (Hostile,), {})("private body")
    together = threading.Barrier(2, timeout=5)

    def runner(row, path):
        together.wait()
        if row == rows[0]:
            raise failure
        return finish(row, path)

    with pytest.raises(Hostile) as raised:
        league.run_league(rows, tmp_path, runner, jobs=2)
    assert raised.value is failure
    path = tmp_path / "results.jsonl"
    assert b"private" not in path.read_bytes()
    saved = {r["match_id"]: r for r in read_log(path)}
    assert saved[rows[0]["match_id"]]["error"] == "ProviderError"
    assert saved[rows[1]["match_id"]]["status"] == "finished"


@pytest.mark.parametrize("keep_going", [False, True])
def test_marker_cleanup_failure_stops_admission_and_drains(tmp_path, monkeypatch, keep_going):
    rows = league.schedule(["a", "b"], [1, 2])[:3]
    stuck = tmp_path / (rows[0]["match_id"] + ".inflight")
    tried = threading.Event()
    unlink = type(tmp_path).unlink

    def guarded(path, *args, **kwargs):
        if path == stuck:
            tried.set()
            raise PermissionError("denied")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "unlink", guarded)
    calls = []

    def runner(row, path):
        calls.append(row["match_id"])
        if row == rows[1]:
            assert tried.wait(5)
        return finish(row, path)

    with pytest.raises(PermissionError):
        league.run_league(rows, tmp_path, runner, jobs=2, continue_on_error=keep_going)
    assert sorted(calls) == sorted(r["match_id"] for r in rows[:2])
    assert [r["match_id"] for r in read_log(tmp_path / "results.jsonl")] == [r["match_id"] for r in rows[:2]]
    assert stuck.exists() and not (tmp_path / (rows[1]["match_id"] + ".inflight")).exists()


def test_unserializable_schedule_fails_before_dispatch(tmp_path):
    rows = league.schedule(["a", "b"], [1])
    rows[1]["note"] = object()
    calls = []

    def runner(row, path):
        calls.append(row["match_id"])
        return finish(row, path)

    with pytest.raises(TypeError):
        league.run_league(rows, tmp_path, runner, jobs=2)
    assert calls == []


def test_second_runner_on_same_directory_fails_fast(tmp_path):
    import fcntl
    rows = league.schedule(["a", "b"], [1])
    with (tmp_path / ".league.lock").open("a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="another league runner"):
            league.run_league(rows, tmp_path, finish)
    assert not (tmp_path / "results.jsonl").exists()
    league.run_league(rows, tmp_path, finish)
    assert len(read_log(tmp_path / "results.jsonl")) == 2



class Shifty:
    """Yields a safe ID on its first traversal and a ledger name afterwards."""
    traversals = 0

    def __iter__(self):
        self.traversals += 1
        yield dict(match_id="safe" if self.traversals == 1 else "spend", p1="a", p2="b", seed=1)


def reused(rows):
    row = {}
    for r in rows:
        row.update(r)
        yield row


@pytest.mark.parametrize("kind", ["generator", "shifty", "reused"])
def test_schedule_iterable_is_snapshotted_once(tmp_path, kind):
    rows = league.schedule(["a", "b"], [1])
    schedule = {"generator": lambda: (r for r in rows), "shifty": Shifty, "reused": lambda: reused(rows)}[kind]()
    expected = ["safe"] if kind == "shifty" else [r["match_id"] for r in rows]
    calls = []

    def runner(row, path):
        calls.append(row["match_id"])
        return finish(row, path)

    league.run_league(schedule, tmp_path, runner)
    assert calls == expected
    assert [r["match_id"] for r in read_log(tmp_path / "results.jsonl")] == expected


class Hostile:
    def __eq__(self, other):
        raise RuntimeError("private")

    __hash__ = object.__hash__


@pytest.mark.parametrize("case", ["arg_eq_raises", "oversized_usage", "builtin_name_spoof"])
def test_error_row_encoding_failures_keep_sibling_rows(tmp_path, case):
    rows = league.schedule(["a", "b"], [1])
    if case == "arg_eq_raises":
        failure, label = ValueError(Hostile()), "ValueError"
    elif case == "oversized_usage":
        failure, label = ProviderFailure("private"), "ProviderError"
        failure.match_usage = {"requests": 10 ** 5001}
    else:
        failure = type("private_name", (Exception,), {"__module__": "builtins"})("private")
        label = "ProviderError"
    together = threading.Barrier(2, timeout=5)

    def runner(row, path):
        together.wait()
        if row == rows[0]:
            raise failure
        return finish(row, path)

    with pytest.raises(type(failure)) as raised:
        league.run_league(rows, tmp_path, runner, jobs=2)
    assert raised.value is failure
    path = tmp_path / "results.jsonl"
    assert b"private" not in path.read_bytes()
    saved = {r["match_id"]: r for r in read_log(path)}
    assert saved[rows[0]["match_id"]]["error"] == label
    assert saved[rows[0]["match_id"]]["winner"] is None
    assert saved[rows[1]["match_id"]]["status"] == "finished"
    assert not list(tmp_path.glob("*.inflight"))


def test_fifo_lock_is_refused_without_blocking(tmp_path):
    import os
    import signal

    os.mkfifo(tmp_path / ".league.lock")

    class Blocked(Exception):
        """Not an OSError, so the lock's own error handling cannot absorb it."""

    def expire(*_):
        raise Blocked("lock open blocked")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.alarm(5)
    try:
        with pytest.raises(RuntimeError, match="non-regular"):
            league.run_league(league.schedule(["a", "b"], [1]), tmp_path, finish)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert not (tmp_path / "results.jsonl").exists()
