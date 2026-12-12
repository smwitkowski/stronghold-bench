"""Offline contracts for reward inputs across observation formats."""

import pytest

from env.rewards import potential


def test_raw_units_count_once_and_explicit_player_overrides_state():
    state = {
        "player": 1,
        "units": [
            {"owner": 1, "type": "lord"},
            {"owner": 2, "type": "archer", "count": 30},
        ],
    }
    assert potential(state) == pytest.approx(0.1)
    assert potential(state, player=2) == pytest.approx(0.05 / 30)


@pytest.mark.parametrize(
    "summary, expected",
    [
        (None, 0.1),
        ([], 0.0),
        ([{"owner": 2, "type": "lord", "count": 0}], 0.0),
        ([{"owner": 2, "type": "archer"}], 0.0),
        (
            [
                {"owner": 1, "type": "archer", "count": 30},
                {"owner": 2, "type": "archer", "count": 15},
                {"owner": 2, "type": "lord", "count": 1},
            ],
            0.125,
        ),
    ],
)
def test_even_empty_summary_takes_precedence_over_raw_counts(summary, expected):
    state = {
        "seat": 2,
        "units": [{"owner": 2, "type": "lord"}],
        "unit_summary": summary,
    }
    assert potential(state) == pytest.approx(expected)


def test_summary_controls_counts_but_raw_lord_health_still_wins():
    state = {
        "units": [{"owner": 1, "type": "lord", "health": 1, "max_health": 4}],
        "unit_summary": [{"owner": 1, "type": "archer", "count": 15}],
        "lord_hp": 80,
        "lord_max_hp": 100,
        "lord_alive": False,
    }
    assert potential(state) == pytest.approx(0.025 + 0.025)
