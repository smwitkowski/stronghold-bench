import json

import pytest

from bridge.commands import SPECS, catalog, reference, validate


def test_catalog_and_enums():
    compact = catalog()
    assert set(compact["commands"]) == set(SPECS)
    assert compact["enums"]["building"] == SPECS["build"]["properties"]["building"]["enum"]
    site_options = compact["enums"]["building"] + compact["enums"]["find_sites.building_extra"]
    assert site_options == SPECS["find_sites"]["properties"]["building"]["enum"]
    assert "pour_oil" not in json.dumps(compact)
    assert len(json.dumps(compact).encode()) < 4096
    entries = catalog("openai")
    assert {entry["function"]["name"] for entry in entries} == set(SPECS)
    assert all(entry["type"] == "function" and entry["function"]["parameters"]["type"] == "object" for entry in entries)
    assert "pour_oil" not in json.dumps(entries)
    full = {entry["function"]["name"]: entry["function"]["parameters"] for entry in entries}
    assert full["build"]["properties"]["building"]["enum"] == SPECS["build"]["properties"]["building"]["enum"]
    assert full["trade"]["properties"]["good"]["enum"] == SPECS["trade"]["properties"]["good"]["enum"]
    from crusader import Game
    assert set(SPECS) <= set(dir(Game))
    for name, param in [("build", "building"), ("recruit", "unit"), ("trade", "good"),
                        ("set_rations", "level"), ("set_stance", "stance"),
                        ("build_wall", "kind"), ("build_siege", "engine"),
                        ("set_workshop_product", "weapon"), ("report", "page"),
                        ("ally_order", "order")]:
        assert SPECS[name]["properties"][param]["enum"]
    assert "#" in reference()


def test_compact_catalog_matches_restricted_tool_order_and_buildings():
    scenario = {"mvm": {"allowed_commands": ["trade", "build"],
                        "allowed_buildings": ["quarry", "hovel"], "excluded_buildings": ["quarry"]}}
    compact = catalog(scenario=scenario)
    full = {entry["function"]["name"]: entry["function"]["parameters"]["properties"]
            for entry in catalog("openai", scenario)}
    assert list(compact["commands"].items()) == [(name, list(props)) for name, props in full.items()]
    assert "recruit" not in compact["commands"]
    assert compact["enums"]["building"] == full["build"]["building"]["enum"] == ["hovel"]
    assert ["hovel", *compact["enums"]["find_sites.building_extra"]] == full["find_sites"]["building"]["enum"]


def test_compact_catalog_owns_its_enum_lists():
    first = catalog()["enums"]
    second = catalog()["enums"]
    assert first == second
    for key, values in first.items():
        assert values is not second[key], key


def test_goods_commands_have_equal_but_independent_enum_lists():
    trade, send, request = (
        SPECS[name]["properties"]["good"]["enum"]
        for name in ("trade", "ally_send_goods", "ally_request_goods")
    )
    assert trade == send == request == catalog()["enums"]["good"]
    assert trade is not send and trade is not request and send is not request


def test_reference_includes_verified_costs():
    from bridge.commands import GAME_REFERENCE
    assert "pikeman (20, pike and metal armor" in GAME_REFERENCE
    assert "swordsman (40, sword and metal armor" in GAME_REFERENCE
    assert "knight (40, sword, metal armor and horse" in GAME_REFERENCE
    assert "oil_smelter 10i 100g" in GAME_REFERENCE
    assert "pitch_ditch 1p" in GAME_REFERENCE


def test_siege_and_economy_reference_and_descriptions():
    from bridge.commands import DESCRIPTIONS, GAME_REFERENCE, openai_tools

    tools = {entry["function"]["name"]: entry["function"] for entry in openai_tools(llm=True)}
    for name in ("man", "unman", "buy_ammo", "throw_cow", "set_workshop_product",
                 "set_building_active", "set_stance", "stop", "patrol", "disband", "repair",
                 "set_gate", "plan_moat", "dig_moat", "fill_moat", "delete_wall", "light_pitch",
                 "oil_duty", "set_food_allowed"):
        assert tools[name]["description"] == DESCRIPTIONS[name]
    assert "siege engines" in tools["attack_ground"]["description"]
    for fact in ("catapult needs 2 crew", "trebuchet 3", "automatically crew", "20 shots",
                 "10 stone", "dairy farm cow", "top-left tile", "partial=true", "all below 5",
                 "10 below 100", "blacksmith (maces or swords)"):
        assert fact in GAME_REFERENCE


def test_health_reference_and_ascii_map_description():
    from bridge.commands import GAME_REFERENCE, openai_tools

    assert "Own units and buildings report exact hp (and max_hp where available)" in GAME_REFERENCE
    assert "visible enemy units and buildings report health as a percentage bar rounded to multiples of 10 from 10 to 100, with a minimum of 10 while alive" in GAME_REFERENCE
    tools = {entry["function"]["name"]: entry["function"] for entry in openai_tools(llm=True)}
    description = tools["ascii_map"]["description"]
    assert "omit bounds" in description and "camera" in description
    assert "all four inclusive integer bounds x0, y0, x1, y1" in description


def test_reference_lists_verified_mobile_siege_costs():
    from bridge.commands import GAME_REFERENCE
    for price in ("catapult 150g", "trebuchet 150g", "battering_ram 150g",
                  "siege_tower 150g", "fire_ballista 150g", "portable_shield 5g"):
        assert price in GAME_REFERENCE
    assert "no wood, stone, iron, or pitch" in GAME_REFERENCE


def test_llm_move_wall_and_end_turn_schemas():
    from bridge.commands import openai_tools

    llm = {entry["function"]["name"]: entry["function"] for entry in openai_tools(llm=True)}
    native = {entry["function"]["name"]: entry["function"] for entry in openai_tools()}
    assert llm["move"]["description"] == "Move selected unit IDs to coordinates, optionally via waypoints."
    props = llm["move"]["parameters"]["properties"]
    assert "after visiting waypoints in order" in props["x"]["description"]
    assert "after visiting waypoints in order" in props["y"]["description"]
    assert "visited in order before the final (x, y)" in props["waypoints"]["description"]
    desc = llm["attack_wall"]["description"]
    for unit in ("archer", "arabian_archer", "crossbowman", "slinger", "horse_archer"):
        assert unit in desc
    assert "cannot damage stone walls" in desc
    assert "max_ticks" not in llm["end_turn"]["parameters"]["properties"]
    assert "max_ticks" not in llm["end_turn"]["parameters"]["required"]
    assert "max_ticks" in native["end_turn"]["parameters"]["properties"]
    validate("end_turn", {"max_ticks": 1})


def test_reference_keep_and_siege_ammo():
    from bridge.commands import GAME_REFERENCE

    assert "Keeps are indestructible and have no enemy health bar" in GAME_REFERENCE
    assert "Kill the enemy lord to win" in GAME_REFERENCE
    assert "lord_health compares remaining health fractions" in GAME_REFERENCE
    assert "Catapults and trebuchets spawn with 20 shots" in GAME_REFERENCE
    assert "buy_ammo refills 20 shots for 10 stone" in GAME_REFERENCE


def test_argument_validation():
    validate("build", {"building": "wheat_farm", "x": 2, "y": 3})
    for args in ({"building": "fake", "x": 2, "y": 3},
                 {"building": "wheat_farm", "x": True, "y": 3},
                 {"building": "wheat_farm", "x": 400, "y": 3},
                 {"building": "wheat_farm", "x": 2},
                 {"building": "wheat_farm", "x": 2, "y": 3, "extra": 1}):
        with pytest.raises(ValueError):
            validate("build", args)


def test_llm_tools_and_limits():
    from bridge.commands import openai_tools
    tools = {entry["function"]["name"]: entry["function"] for entry in openai_tools(llm=True)}
    assert not {"select", "commands", "health", "ally_order"} & tools.keys()
    assert "ally_order" in {x["function"]["name"] for x in openai_tools({"allies": [2]}, llm=True)}
    assert all(tool["description"].endswith(".") for tool in tools.values())
    ids = tools["move"]["parameters"]["properties"]["unit_ids"]
    assert ids["type"] == "array" and ids["minItems"] == 1
    assert SPECS["move"]["properties"]["unit_ids"]["type"] == ["array", "null"]
    buildings = set(SPECS["build"]["properties"]["building"]["enum"])
    engines = set(SPECS["build_siege"]["properties"]["engine"]["enum"])
    sites = set(SPECS["find_sites"]["properties"]["building"]["enum"])
    assert sites == buildings | engines
    for engine in engines:
        validate("find_sites", {"building": engine})
        with pytest.raises(ValueError):
            validate("build", {"building": engine, "x": 2, "y": 3})
    assert {"brazier", "mangonel", "ballista"} <= set(SPECS["build"]["properties"]["building"]["enum"])
    for name, args in [("find_sites", {"building": "woodcutter", "limit": 51}),
                       ("recruit", {"unit": "archer", "count": 51}),
                       ("trade", {"good": "wood", "qty": 501}),
                       ("patrol", {"unit_ids": [1], "points": []}),
                       ("move", {"unit_ids": [1], "x": 1, "y": 2, "waypoints": []})]:
        with pytest.raises(ValueError):
            validate(name, args)


def test_model_tool_call_coercion():
    from bridge.commands import coerce_tool_call
    name, args = coerce_tool_call("attack", {"unit_ids": '["1", 2]', "building_id": "3"})
    assert (name, args) == ("attack_building", {"unit_ids": [1, 2], "building_id": 3})
    validate(name, args)
    assert coerce_tool_call("move", {"unit_ids": 7, "x": 1.0, "y": "2"})[1] == {"unit_ids": [7], "x": 1, "y": 2}
    assert coerce_tool_call("set_gate", {"building_id": 1, "open": "false"})[1]["open"] is False
    with pytest.raises(ValueError, match="got bool"):
        validate("look", coerce_tool_call("look", {"x": True, "y": 2})[1])


def test_match_catalog_hides_unavailable_actions():
    from bridge.commands import openai_tools
    for scenario in ({"mvm": {}}, {"skirmish": True}):
        tools = {entry["function"]["name"]: entry["function"] for entry in openai_tools(scenario, llm=True)}
        assert "set_food_allowed" not in tools
        assert "merit" not in tools["report"]["parameters"]["properties"]["page"]["enum"]
        assert "keep" not in tools["build"]["parameters"]["properties"]["building"]["enum"]
