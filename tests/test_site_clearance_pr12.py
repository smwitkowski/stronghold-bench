from bridge import commands, memory


def terrain():
    t = memory.Terrain.__new__(memory.Terrain)
    n = memory.MAP_SIDE ** 2
    t.row_start = [y * memory.MAP_SIDE for y in range(memory.MAP_SIDE)]
    t.row_lo = t.row_start[:]
    t.row_hi = [i + memory.MAP_SIDE for i in t.row_start]
    t.logic = [memory.L_LAND] * n
    t.logic2 = [memory.FARMABLE] * n
    t.building = [0] * n
    t.unit = [0] * n
    t.height = [0] * n
    return t


def test_sites_clearance_nonoverlap_and_fallback():
    t = terrain()
    t.building[t.tile(10, 10)] = 1
    region = {y: (6, 14) for y in range(6, 15)}
    sites = t.find_sites("woodcutter", limit=2, near=(7, 7), region=region, probe_limit=None)
    assert len(sites) == 2
    a, b = sites
    assert abs(a["x"] - b["x"]) >= 3 or abs(a["y"] - b["y"]) >= 3
    assert all(not (s["x"] <= 10 <= s["x"] + 2 and s["y"] <= 10 <= s["y"] + 2) for s in sites)
    one = t.find_sites("woodcutter", limit=1, near=(7, 7), region=region, probe_limit=None)[0]
    assert not (one["x"] - 1 <= 10 <= one["x"] + 3 and one["y"] - 1 <= 10 <= one["y"] + 3)
    narrow = {y: (7, 9) for y in range(7, 10)}
    assert t.find_sites("woodcutter", limit=1, near=(7, 7), region=narrow, probe_limit=None) == [{"x": 7, "y": 7}]


def test_tree_and_wheat_legend():
    t = terrain()
    t.logic[t.tile(1, 1)] |= memory.L_TREES
    assert t.char(1, 1, {}) == "T"
    assert t.char(1, 1, {}, view_version=1) == "^"
    t.building[t.tile(1, 1)] = 3
    assert t.char(1, 1, {3: "wheat_farm"}) == "W"
    assert "T for trees" in commands.GAME_REFERENCE


def test_building_enum_exclusions():
    tools = commands.openai_tools({"excluded_buildings": ["woodcutter"], "allowed_buildings": ["woodcutter", "quarry"]})
    schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
    for name in ("build", "find_sites"):
        options = schemas[name]["properties"]["building"]["enum"]
        assert "woodcutter" not in options and "quarry" in options
    assert "catapult" in schemas["find_sites"]["properties"]["building"]["enum"]
