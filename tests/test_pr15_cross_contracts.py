"""Cross-layer contracts for the published match command surface."""
import inspect
import json
from unittest.mock import patch

import pytest
from crusader import Game as SDKGame

from bridge.commands import SPECS, openai_tools, validate
from bridge.game import Game as BridgeGame
from bridge.memory import BUILDINGS, MOUNTS

# The referee handles these itself, or adapts their arguments before dispatch.
REFEREE_HANDLED = {"health", "commands", "events", "end_turn", "select", "ascii_map", "look", "nearest_legal_point"}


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


def _example_argument(prop, number):
    if "enum" in prop:
        return prop["enum"][-1]
    if prop["type"] == "boolean":
        return True
    if "items" in prop:
        if prop["items"]["type"] == "array":
            return [[11, 12], [9, 10]]
        return [9, 3, 9]
    # Distinct integers make swapped coordinates and IDs visible.
    return number


@pytest.mark.parametrize("name", sorted(SPECS))
def test_sdk_sends_published_command_and_arguments(name):
    properties = SPECS[name]["properties"]
    expected = {key: _example_argument(prop, i) for i, (key, prop) in enumerate(properties.items(), 3)}
    # IDs and paths accept one-shot iterables; preserve order and duplicates on the wire.
    args = {k: iter(v) if isinstance(v, list) else v for k, v in expected.items()}
    with patch("http.client.HTTPConnection") as http:
        connection = http.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{}'
        getattr(SDKGame("http://bridge.invalid"), name)(**args)

    connection.request.assert_called_once()
    method, path, body, _ = connection.request.call_args.args
    if name == "health":
        assert (method, path, body) == ("GET", "/health", None)
    else:
        assert (method, path) == ("POST", f"/api/{name}")
        payload = json.loads(body)
        validate(name, payload)
        assert payload == expected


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
