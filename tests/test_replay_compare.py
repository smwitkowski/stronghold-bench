"""Offline replay comparisons using independently signed referee logs."""

from contextlib import closing

import pytest

from bridge.referee import Log
from eval.replay import compare


def episode(path, key, *, start=None, middle=None, count=3, error=None):
    pins = {
        "scenario_name": "cpu",
        "scenario": {"ai_seat": 2},
        "scenario_sha256": "scenario",
        "seed": 1,
        "tick": 0,
        "tick_budget": 100,
        "exe_sha256": "exe",
        "ucp3_version": "3.0",
        "module_sha256": "module",
        "save_sha256": "save",
    }
    with closing(Log(path, key)) as log:
        log.write("start", **(pins | (start or {})))
        for index in range(count):
            row = {
                "slice": index,
                "tick": 10 * (index + 1),
                "ticks_run": 10,
                "fingerprint": f"state-{index}",
                "match_over": None,
            }
            if index == 1 and middle:
                row.update(middle)
            log.write("slice", **row)
        if error:
            log.write("match_end", outcome={"error": error})
    return path


def test_identical_states_require_both_logs_to_authenticate(tmp_path):
    original = episode(tmp_path / "original", b"original")
    fresh = episode(tmp_path / "fresh", b"fresh")
    assert compare(original, fresh, b"original", b"fresh") == "REPLAY-SAME"
    with pytest.raises(ValueError, match="invalid log"):
        compare(original, fresh, b"original")
    with pytest.raises(ValueError, match="invalid log"):
        compare(original, fresh, b"fresh")


@pytest.mark.parametrize(
    "field, value",
    [
        ("scenario", {"ai_seat": 1}),
        ("seed", 2),
        ("scenario_sha256", "other"),
        ("tick", 1),
        ("tick_budget", 200),
        ("exe_sha256", "other"),
        ("ucp3_version", "3.1"),
        ("module_sha256", "other"),
        ("save_sha256", "other"),
    ],
)
def test_different_start_pins_rejected_even_when_states_match(tmp_path, field, value):
    original = episode(tmp_path / "original", b"original")
    fresh = episode(tmp_path / "fresh", b"fresh", start={field: value})
    with pytest.raises(ValueError, match=f"start {field}$"):
        compare(original, fresh, b"original", b"fresh")


@pytest.mark.parametrize(
    "field, value", [("fingerprint", "drift"), ("tick", 19), ("ticks_run", 9)]
)
def test_middle_slice_divergence_survives_matching_final_state(tmp_path, field, value):
    original = episode(tmp_path / "original", b"original")
    fresh = episode(tmp_path / "fresh", b"fresh", middle={field: value})
    with pytest.raises(ValueError, match=f"slice 1 {field}$"):
        compare(original, fresh, b"original", b"fresh")


def test_valid_signed_prefix_is_not_a_complete_replay(tmp_path):
    original = episode(tmp_path / "original", b"original")
    prefix = episode(tmp_path / "prefix", b"fresh", count=2)
    with pytest.raises(ValueError, match="slice count"):
        compare(original, prefix, b"original", b"fresh")


def test_execution_error_after_last_matching_slice_changes_outcome(tmp_path):
    original = episode(tmp_path / "original", b"original", error="timeout")
    fresh = episode(tmp_path / "fresh", b"fresh", error="disconnect")
    with pytest.raises(ValueError, match="REPLAY-DIFF: outcome"):
        compare(original, fresh, b"original", b"fresh")
