"""Regression cases for append-only league results and paired sampling."""

import math

import pytest

from eval.league import schedule
from eval.ratings import _latest_matches, paired_sign_test, rate


def test_win_probability_bounds_extreme_rating_gaps():
    from eval.ratings import _win_probability

    assert _win_probability(-1000.0) == 1.0 / (1.0 + math.exp(40.0))
    assert _win_probability(0.0) == 0.5
    assert _win_probability(1000.0) == 1.0 / (1.0 + math.exp(-40.0))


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


def test_only_anchor_remains_when_no_games_are_scorable():
    rows = [
        {"p1": "a", "p2": "b", "error": "timeout"},
        {"p1": "a", "p2": "c", "status": "budget_stopped"},
    ]
    assert rate(rows, anchor="a", resamples=1000) == {
        "players": {"a": {
            "rating": 1000, "low": 1000, "high": 1000,
            "games": 0, "wins": 0, "draws": 0, "losses": 0,
        }},
        "errors": 1, "unfinished": 1,
    }


def test_single_surviving_unit_needs_no_bootstrap_draws(monkeypatch):
    from eval import ratings

    rows = [
        {"unit_id": 1, "p1": "a", "p2": "b", "winner": 1},
        {"unit_id": 1, "p1": "b", "p2": "a", "winner": None},
        {"unit_id": 2, "status": "budget_stopped"},
        {"unit_id": 3, "error": "timeout"},
    ]

    def unexpected_draw(self, units):
        pytest.fail("every resample would select the same unit")

    monkeypatch.setattr(ratings.random.Random, "choice", unexpected_draw)
    result = rate(iter(rows), anchor="b")
    assert result["unfinished"] == result["errors"] == 1
    player = result["players"]["a"]
    assert player["wins"] == player["draws"] == 1
    assert player["low"] == player["rating"] == player["high"] > 1000


def test_distinct_units_with_equal_pair_totals_need_no_bootstrap_draws(monkeypatch):
    from eval import ratings

    # A split and two draws both give each player one point from two games.
    rows = [
        dict(row, winner=1 if row["seed"] == 1 else None)
        for row in schedule(["a", "b"], [1, 2])
    ]

    def unexpected_draw(self, units):
        pytest.fail("both units contribute the same games and score")

    monkeypatch.setattr(ratings.random.Random, "choice", unexpected_draw)
    player = rate(rows, anchor="b")["players"]["a"]
    assert player == {
        "rating": 1000, "low": 1000, "high": 1000,
        "games": 4, "wins": 1, "draws": 2, "losses": 1,
    }


def test_bootstrap_fits_each_distinct_order_of_equal_pair_totals_once(monkeypatch):
    from eval import ratings

    rows = [
        {"unit_id": unit, "p1": "a", "p2": opponent, "winner": 1}
        for unit, opponents in enumerate(["bc", "cb"])
        for opponent in opponents
    ]
    orders = []

    def record(players, counts):
        orders.append(tuple(counts))
        return [0.0] * len(players)

    monkeypatch.setattr(ratings, "_fit", record)
    rate(rows, anchor="a", resamples=1000)
    assert sorted(orders) == [((0, 1), (0, 2)), ((0, 2), (0, 1))]


def test_unplayed_default_anchor_centers_a_decisive_pair_on_the_prior():
    rows = [{"unit_id": 1, "p1": "a", "p2": "b", "winner": 1}]
    players = rate(rows, resamples=1000)["players"]
    assert players["lord:rat"] == {
        "rating": 1000, "low": 1000, "high": 1000,
        "games": 0, "wins": 0, "draws": 0, "losses": 0,
    }
    winner, loser = players["a"]["rating"], players["b"]["rating"]
    assert winner > 1000 > loser
    assert winner + loser == pytest.approx(2000, abs=1e-6)
    # One win plus one virtual draw: expected points must sum to 1.5.
    vs_loser = 1 / (1 + 10 ** ((loser - winner) / 400))
    vs_prior = 1 / (1 + 10 ** ((1000 - winner) / 400))
    assert vs_loser + vs_prior == pytest.approx(1.5, abs=1e-9)


def test_disconnected_pairs_are_reanchored_in_each_bootstrap_sample():
    rows = [
        {"unit_id": 1, "p1": "a", "p2": "b", "winner": 1},
        {"unit_id": 2, "p1": "c", "p2": "d", "winner": 1},
    ]
    players = rate(rows, anchor="a", resamples=1000, seed=7)["players"]
    anchor, other = players["a"], players["c"]
    assert anchor["low"] == anchor["rating"] == anchor["high"] == 1000
    assert other["rating"] == pytest.approx(1000)
    # Each pair can be sampled twice while the other is absent. Swapping
    # which pair repeats reverses the gap between the two winners.
    assert other["low"] < 1000 < other["high"]
    assert other["low"] + other["high"] == pytest.approx(2000, abs=1e-6)


def test_bootstrap_fits_each_distinct_head_to_head_total_once(monkeypatch):
    from eval import ratings

    rows = [
        {"unit_id": 1, "p1": "a", "p2": "b", "winner": 1},
        {"unit_id": 2, "p1": "b", "p2": "a", "winner": 1},
        {"unit_id": 2, "p1": "a", "p2": "b", "winner": 1},
    ]
    fitted = []
    original = ratings._fit

    def record(players, counts):
        fitted.append(tuple(counts[(0, 1)]))
        return original(players, counts)

    monkeypatch.setattr(ratings, "_fit", record)
    player = rate(rows, anchor="b", resamples=1000)["players"]["a"]
    # Both units contribute one win for a, but only the second includes a loss.
    assert sorted(fitted) == [(2, 2), (3, 2), (4, 2)]
    assert player["low"] == 1000 < player["rating"] < player["high"]


def test_repeated_bootstrap_totals_respect_anchor_changes_between_calls():
    rows = [
        {"unit_id": 1, "p1": "a", "p2": "b", "winner": 1},
        {"unit_id": 2, "p1": "b", "p2": "a", "winner": None},
    ]
    first = rate(rows, anchor="a", resamples=1000)["players"]
    second = rate(rows, anchor="b", resamples=1000)["players"]
    for field in ("rating", "low", "high"):
        assert first["a"][field] == second["b"][field] == 1000
    # Changing the anchor negates the gap in each draw and swaps its tails.
    assert first["b"]["rating"] < 1000 < second["a"]["rating"]
    assert first["b"]["low"] + second["a"]["high"] == pytest.approx(2000)
    assert first["b"]["high"] == second["a"]["low"] == 1000


def test_seeded_bootstrap_resamples_swapped_games_together():
    rows = schedule(["a", "b"], range(8))
    winners = [1, 2, 1, None, 2, 1, 1, 1, None, None, 1, 2, 1, 2, 1, 2]
    for row, winner in zip(rows, winners, strict=True):
        row["winner"] = winner

    result = rate(iter(rows), anchor="b", resamples=1000, seed=23)
    # Return legs can finish in reverse order without changing first-seen units.
    interleaved = rows[::2] + rows[::-2]
    assert rate(iter(interleaved), anchor="b", resamples=1000, seed=23) == result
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
