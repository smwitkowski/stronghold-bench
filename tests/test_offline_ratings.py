"""Regression cases for append-only league results and paired sampling."""

import math

import pytest

from eval.league import schedule
from eval.ratings import _latest_matches, paired_sign_test, rate


def test_latest_matches_distinguishes_missing_ids_from_explicit_ids():
    rows = [
        {"winner": 1},
        {"match_id": None, "error": "retry"},
        {"match_id": 0, "winner": 2},
        {"winner": 2},
        {"match_id": None, "winner": 1},
    ]
    assert _latest_matches(iter(rows)) == [rows[0], rows[4], rows[2], rows[3]]


def test_wall_clock_draws_ignore_missing_or_stale_winners_without_mutating_rows():
    stopped = {"status": "unfinished", "unfinished_reason": "wall_clock", "unit_id": 1}
    rows = [
        dict(stopped, p1="a", p2="b"),
        dict(stopped, p1="b", p2="a", winner=1),
        {"unit_id": 2, "p1": "a", "p2": "b", "winner": 1},
    ]
    original = [row.copy() for row in rows]
    explicit = [dict(row, status="finished", winner=None) for row in rows[:2]]
    expected = rate([*explicit, rows[2]], anchor="b", resamples=1000)

    assert rate(iter(rows), anchor="b", resamples=1000, unfinished_as_draws=True) == expected
    assert rows == original


def test_finished_match_still_requires_winner_with_unfinished_as_draws():
    row = {"status": "finished", "unit_id": 1, "p1": "a", "p2": "b"}
    with pytest.raises(KeyError, match="winner"):
        rate([row], anchor="b", resamples=1000, unfinished_as_draws=True)


def test_seeded_bootstrap_resamples_swapped_games_together():
    rows = schedule(["a", "b"], range(8))
    winners = [1, 2, 1, None, 2, 1, 1, 1, None, None, 1, 2, 1, 2, 1, 2]
    for row, winner in zip(rows, winners, strict=True):
        row["winner"] = winner

    result = rate(iter(rows), anchor="b", resamples=1000, seed=23)
    assert result["players"]["a"] == pytest.approx({
        "rating": 1157.06909899, "low": 957.68330047, "high": 1425.34282374,
        "games": 16, "wins": 10, "draws": 3, "losses": 3,
    }, abs=1e-7)
    assert result["players"]["b"]["rating"] == 1000
    assert paired_sign_test(rows, "a", "b") == {
        "positive": 5, "negative": 1, "ties": 2, "p_value": 0.21875,
    }


def test_seeded_ratings_with_multiple_opponents_and_reversed_seats():
    rows = [
        {"unit_id": unit, "p1": p1, "p2": p2, "winner": winner}
        for unit, (p1, p2, winner) in enumerate([
            ("c", "b", 2), ("a", "c", 1), ("b", "a", None),
            ("a", "b", 2), ("c", "a", 2), ("b", "c", None),
        ])
    ]

    players = rate(rows, anchor="b", resamples=1000, seed=17)["players"]
    assert players["a"] == pytest.approx({
        "rating": 943.04931920, "low": 695.01491799, "high": 1243.41549846,
        "games": 4, "wins": 2, "draws": 1, "losses": 1,
    }, abs=1e-7)
    assert players["c"] == pytest.approx({
        "rating": 710.92574400, "low": 362.81848495, "high": 929.85740871,
        "games": 4, "wins": 0, "draws": 1, "losses": 3,
    }, abs=1e-7)


@pytest.mark.parametrize("positive,negative", [(0, 8), (4, 4), (3, 8), (625, 575)])
def test_paired_sign_test_matches_exact_binomial_tail(positive, negative):
    n = positive + negative
    rows = schedule(["a", "b"], range(n))
    for row in rows:
        winner = "a" if row["seed"] < positive else "b"
        row["winner"] = 1 if row["p1"] == winner else 2

    tail = sum(math.comb(n, i) for i in range(min(positive, negative) + 1))
    assert paired_sign_test(rows, "a", "b") == {
        "positive": positive, "negative": negative, "ties": 0,
        "p_value": min(1.0, 2 * tail / 2**n),
    }


def test_latest_attempt_precedes_filtering_and_sign_test_needs_swapped_seats():
    rows = [dict(row, winner=1) for row in schedule(["a", "b"], range(4))]
    rows.extend([
        dict(rows[0], error="failed"),
        dict(rows[2], status="budget_stopped"),
        dict(rows[4], status="unfinished", unfinished_reason="wall_clock"),
        dict(rows[7], p1="a", p2="b"),
    ])
    result = rate(rows, anchor="a", resamples=1000, unfinished_as_draws=True)
    assert (result["errors"], result["unfinished"]) == (1, 1)
    assert result["players"]["a"]["games"] == 6
    assert result["players"]["a"]["draws"] == 1
    assert paired_sign_test(rows, "a", "b") == {
        "positive": 0, "negative": 0, "ties": 0, "p_value": 1.0,
    }
