"""Offline checks for streaming signed referee audits."""
import weakref
from contextlib import closing

import pytest

from bridge.referee import Log
from eval import verify


def test_file_audit_releases_events_and_still_checks_their_signatures(tmp_path, monkeypatch):
    path = tmp_path / "match.jsonl"
    with closing(Log(path, b"offline")) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="cpu", scenario_sha256="hash")
        log.write("event", tick=11)
        log.write("submission", stage="parse", player=1, ok=False)
        log.write("slice", slice=0, tick=12, fingerprint="a", match_over=None)
    path.write_text(path.read_text().replace('"tick": 11', '"tick": 10'))

    class Event(dict):
        pass

    read = verify._iter_log

    def tracked_rows(path):
        rows = read(path)
        yield next(rows)
        event = Event(next(rows))
        ref = weakref.ref(event)
        yield event
        del event
        yield next(rows)
        assert ref() is None, "audit retained a past event"
        yield from rows

    monkeypatch.setattr(verify, "_iter_log", tracked_rows)
    audit = verify.verify(path, b"offline")
    assert audit["errors"] == ["invalid MAC at entry 1"]
    assert audit["refusals"]["parse"] == {1: 1}
    assert audit["slices"][0]["tick"] == 12


def test_audit_rejects_spliced_logs_even_when_each_row_is_signed(tmp_path):
    def match(seed):
        path = tmp_path / f"match-{seed}.jsonl"
        with closing(Log(path, b"offline")) as log:
            log.write("start", scenario={}, seed=seed, tick=0, scenario_name="cpu", scenario_sha256="hash")
            log.write("event", tick=1)
            log.write("slice", slice=0, tick=2, fingerprint="a", match_over={"winner": 1})
            log.write("match_end", outcome={"winner": 1})
        assert verify.verify_file(path, b"offline")
        return path.read_bytes().splitlines(keepends=True)

    # Same key and sequence numbers; only the link across the splice is wrong.
    path = tmp_path / "spliced.jsonl"
    path.write_bytes(b"".join(match(1)[:2] + match(2)[2:]))
    audit = verify.verify(path, b"offline")
    assert audit == verify.verify(verify.read_log(path), b"offline")
    assert not audit["valid"]
    assert audit["errors"] == ["broken chain at entry 2"]


@pytest.mark.parametrize("seq", [pytest.param(0, id="repeated"), pytest.param(2, id="skipped")])
def test_audit_checks_sequence_even_when_signatures_and_links_are_valid(tmp_path, seq):
    path = tmp_path / "match.jsonl"
    with closing(Log(path, b"offline")) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="cpu", scenario_sha256="hash")
        # Override the event number before signing, not by editing the exported file.
        log.write("event", tick=1, seq=seq)
        log.write("slice", slice=0, tick=2, fingerprint="a", match_over=None)

    audit = verify.verify(path, b"offline")
    assert audit == verify.verify(verify.read_log(path), b"offline")
    assert not audit["valid"]
    assert audit["errors"] == ["broken chain at entry 1"]


@pytest.mark.parametrize(("before", "after", "errors"), [
    (False, False, []),
    (True, False, ["expected one initial start record"]),
    (False, True, ["inconsistent match_end"]),
])
def test_file_audit_counts_nonstructural_rows_at_boundaries(tmp_path, before, after, errors):
    path = tmp_path / "match.jsonl"
    with closing(Log(path, b"offline")) as log:
        if before:
            log.write("event", tick=0)
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="cpu", scenario_sha256="hash")
        log.write("slice", slice=0, tick=1, fingerprint="a", match_over={"winner": 1})
        log.write("match_end", outcome={"winner": 1})
        if after:
            log.write("event", tick=1)

    audit = verify.verify(str(path), "offline")
    assert audit["errors"] == errors
    assert audit == verify.verify(verify.read_log(path), b"offline")


@pytest.mark.parametrize(("match_over", "outcome", "errors"), [
    pytest.param(None, None, [], id="unfinished-prefix"),
    pytest.param(None, {"error": "failed to advance"}, [], id="execution-error"),
    pytest.param(None, {"winner": 1}, ["inconsistent match_end"], id="premature-winner"),
    pytest.param({"winner": 1}, None, ["terminal slice missing match_end"], id="truncated"),
    pytest.param({"winner": 1}, {"winner": 1}, [], id="complete"),
    pytest.param({"winner": 1}, {"winner": 2}, ["inconsistent match_end"], id="wrong-winner"),
    pytest.param({"winner": 1}, {"error": "late"}, ["inconsistent match_end"], id="error-after-win"),
])
def test_signed_match_end_must_agree_with_last_slice(tmp_path, match_over, outcome, errors):
    path = tmp_path / "match.jsonl"
    with closing(Log(path, b"offline")) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="cpu", scenario_sha256="hash")
        log.write("slice", slice=0, tick=1, fingerprint="a", match_over=None)
        log.write("slice", slice=1, tick=2, fingerprint="b", match_over=match_over)
        if outcome is not None:
            log.write("match_end", tick=2, outcome=outcome)

    audit = verify.verify(path, b"offline")
    assert audit == verify.verify(verify.read_log(path), b"offline")
    assert audit["errors"] == errors
    assert audit["valid"] is (not errors)
    assert audit["outcome"] == outcome


def test_file_audit_closes_stream_when_row_processing_raises(tmp_path, monkeypatch):
    path = tmp_path / "match.jsonl"
    path.write_text("null\n{}\n")
    rows = verify._iter_log(path)
    monkeypatch.setattr(verify, "_iter_log", lambda path: rows)
    with pytest.raises(TypeError):
        verify.verify(path, b"offline")
    assert list(rows) == []


def test_caller_supplied_one_shot_iterator_still_fails_validation(tmp_path):
    path = tmp_path / "match.jsonl"
    with closing(Log(path, b"offline")) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="cpu", scenario_sha256="hash")
        log.write("submission", stage="parse", player=1, ok=False)
    rows = verify.read_log(path)
    assert verify.verify(rows, b"offline")["valid"]
    audit = verify.verify(iter(rows), b"offline")
    assert audit["errors"] == ["expected one initial start record"]
    assert audit["refusals"]["parse"] == {1: 1}
