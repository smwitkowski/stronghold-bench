"""Cross-layer contracts for the published match command surface."""
import inspect

import pytest

from bridge.commands import SPECS, openai_tools
from bridge.game import Game as BridgeGame
from bridge.memory import BUILDINGS, MOUNTS
from crusader import Game as SDKGame


# The referee handles these itself, or adapts their arguments before dispatch.
REFEREE_HANDLED = {"health", "commands", "events", "end_turn", "select", "ascii_map", "look"}


@pytest.mark.parametrize("name", sorted(SPECS))
def test_schema_arguments_reach_sdk_and_game(name):
    properties = set(SPECS[name]["properties"])
    sdk = inspect.signature(getattr(SDKGame, name)).parameters
    assert properties <= set(sdk)
    if name in REFEREE_HANDLED:
        return
    game_name = "attack" if name == "attack_building" else name
    game = inspect.signature(getattr(BridgeGame, game_name)).parameters
    # The referee combines near_x and near_y into the Game's near tuple.
    if name == "find_sites":
        properties -= {"near_x", "near_y"}
        assert "near" in game
    assert properties <= set(game)
    # Ally commands are single-player Game APIs, not two-seat match commands.
    if not name.startswith("ally_"):
        assert "player" in game


def test_match_schemas_exclude_unavailable_choices():
    scenario = {"mvm": {}}
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in openai_tools(scenario, llm=True)}
    assert "keep" not in tools["build"]["properties"]["building"]["enum"]
    assert "keep" not in tools["find_sites"]["properties"]["building"]["enum"]
    assert "merit" not in tools["report"]["properties"]["page"]["enum"]
    assert "set_food_allowed" not in tools


def test_build_schema_contains_only_recognized_buildings():
    build = set(SPECS["build"]["properties"]["building"]["enum"])
    assert build <= set(BUILDINGS) | set(MOUNTS) | {"brazier"}
