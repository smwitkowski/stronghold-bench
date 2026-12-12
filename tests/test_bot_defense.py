"""Offline checks for the home guard's choice of target."""
from unittest.mock import Mock

import pytest

from env.bots import BotConfig, StrongholdBot


@pytest.mark.parametrize(
    ("positions", "target"),
    [
        ([(45, 40)], 9),  # Exactly 25 tiles from the keep center (30, 20).
        ([(45, 41)], None),
        ([(30, 32), (33, 24), (35, 20)], 8),  # First of two equally close units.
    ],
)
def test_home_guard_targets_nearest_visible_enemy(positions, target):
    bot = StrongholdBot(BotConfig(), player=2)
    bot.pools["home_guard"].update({12, 3})
    game = Mock()
    units = [
        {"id": 1, "owner": 2, "x": 30, "y": 20},
        {"id": 2, "owner": 0, "x": 30, "y": 20},
        {"id": 4, "x": 30, "y": 20},
        {"id": 5, "owner": 1, "x": None, "y": 20},
        {"id": 6, "owner": 1, "x": 30},
    ]
    units.extend(
        {"id": 9 - i, "owner": 1, "x": x, "y": y}
        for i, (x, y) in enumerate(positions)
    )

    bot._defense_step(game, {"units": units}, {"x": 27, "y": 17})

    if target is None:
        game.attack.assert_not_called()
    else:
        game.attack.assert_called_once_with([3, 12], target)
