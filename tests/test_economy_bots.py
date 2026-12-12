"""Offline SDK call sequences for the two economy openings."""
from unittest.mock import Mock, call

import pytest

from env.opponents import EconomyBot, TurtleBot


def test_turtle_alternates_buildings_even_after_missing_a_site():
    bot = TurtleBot()
    game = Mock()
    game.find_sites.side_effect = [[], [{"x": 2, "y": 3}], [{"x": 4, "y": 5}]]

    for _ in range(5):
        bot.step(game)

    assert game.method_calls == [
        call.set_tax(1),
        call.set_rations("normal"),
        call.find_sites("woodcutter", limit=1),
        call.find_sites("apple_orchard", limit=1),
        call.build("apple_orchard", 2, 3),
        call.find_sites("woodcutter", limit=1),
        call.build("woodcutter", 4, 5),
    ]
    assert bot.turn == 5


def test_economy_reads_state_each_turn_and_switches_to_rush_on_fourth_step():
    bot = EconomyBot()
    game = Mock()
    game.state.return_value = {}
    game.find_sites.side_effect = [[{"x": 7, "y": 8}], []]

    for _ in range(4):
        bot.step(game)

    assert game.method_calls == [
        call.state(), call.set_tax(1),
        call.state(), call.set_rations("normal"),
        call.state(), call.find_sites("woodcutter", limit=1), call.build("woodcutter", 7, 8),
        call.state(), call.find_sites("mercenary_post", limit=1),
    ]
    assert bot.turn == 4
    assert bot.pending == ["set_tax", "set_rations", "build"]


@pytest.mark.parametrize("policy", [TurtleBot, EconomyBot])
def test_site_lookup_error_still_advances_the_turn(policy):
    bot = policy()
    bot.turn = 2
    game = Mock()
    game.find_sites.side_effect = RuntimeError("lookup failed")

    with pytest.raises(RuntimeError, match="lookup failed"):
        bot.step(game)

    assert bot.turn == 3
    assert bot.pending == []
