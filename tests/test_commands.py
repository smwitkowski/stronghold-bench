import json

import pytest

from bridge.commands import SPECS, catalog, reference, validate


def test_catalog_and_enums():
    compact = catalog()
    assert set(compact["commands"]) == set(SPECS)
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


def test_argument_validation():
    validate("build", {"building": "wheat_farm", "x": 2, "y": 3})
    for args in ({"building": "fake", "x": 2, "y": 3},
                 {"building": "wheat_farm", "x": True, "y": 3},
                 {"building": "wheat_farm", "x": 400, "y": 3},
                 {"building": "wheat_farm", "x": 2},
                 {"building": "wheat_farm", "x": 2, "y": 3, "extra": 1}):
        with pytest.raises(ValueError):
            validate("build", args)
