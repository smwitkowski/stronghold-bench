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
    assert abs(a["x"] - b["x"]) >= 4 or abs(a["y"] - b["y"]) >= 4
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


def test_queued_buildings_get_clearance_and_fallback():
    t = terrain()
    region = {y: (6, 14) for y in range(6, 15)}
    site = t.find_sites("woodcutter", limit=1, near=(7, 7), taken={(10, 10): "queued"},
                        region=region, probe_limit=None)[0]
    assert not (site["x"] - 1 <= 10 <= site["x"] + 3 and site["y"] - 1 <= 10 <= site["y"] + 3)
    narrow = {y: (7, 9) for y in range(7, 10)}
    assert t.find_sites("woodcutter", limit=1, near=(7, 7), taken={(10, 10): "queued"},
                        region=narrow, probe_limit=None) == [{"x": 7, "y": 7}]


def test_probe_limit_reports_when_only_deferred_candidates_remain():
    t = terrain()
    # (7, 7) is deferred for clearance. The clear site at (8, 7) is refused.
    for cap, expected, limited in [(1, [], True), (2, [{"x": 7, "y": 7}], False),
                                   (None, [{"x": 7, "y": 7}], False)]:
        diagnostics = {}
        result = t.find_sites("woodcutter", limit=1, near=(7, 7), taken={(6, 7): "queued"},
                              region={y: (7, 10) for y in range(7, 10)}, accept=lambda x, y: x == 7,
                              probe_limit=cap, diagnostics=diagnostics)
        assert result == expected
        assert diagnostics["probe_limit_reached"] is limited
        assert diagnostics["probes"] == (1 if limited else 2)



def test_probe_limit_diagnostic_leaves_probe_order_and_replies_unchanged():
    """Only the diagnostic changed: each cap probes a prefix of the same order and returns the same sites."""
    t = terrain()
    # (7, 7) is nearest but deferred for clearance; the game refuses both clear sites, (8, 7) and (9, 7).
    region = {y: (7, 11) for y in range(7, 10)}
    taken = {(6, 7): "queued"}
    full = None
    for cap in (1, 2, None):
        runs = []
        for diagnostics in (None, {}):
            probes = []
            accept = lambda x, y: probes.append((x, y)) or x == 7
            result = t.find_sites("woodcutter", limit=1, near=(7, 7), taken=taken, region=region,
                                  accept=accept, probe_limit=cap, diagnostics=diagnostics)
            runs.append((probes, result))
        assert runs[0] == runs[1]  # collecting diagnostics never changes probes or replies
        probes, result = runs[0]
        if cap is None:
            full = probes
            assert result == [{"x": 7, "y": 7}]
            assert not diagnostics["probe_limit_reached"]
        else:
            assert len(probes) == cap
            assert diagnostics["probes"] == cap
        # Exhaustion is reported whenever a deferred candidate was left unprobed.
        assert diagnostics["probe_limit_reached"] is (result == [])
    assert full == [(8, 7), (9, 7), (7, 7)]
    for cap in (1, 2):
        probes = []
        t.find_sites("woodcutter", limit=1, near=(7, 7), taken=taken, region=region,
                     accept=lambda x, y: probes.append((x, y)) or x == 7, probe_limit=cap)
        assert probes == full[:cap]

def test_scenario_hunter_exclusions():
    import json
    from pathlib import Path

    scenarios = Path(__file__).resolve().parents[1] / "bridge" / "scenarios"
    for name in ("cpu-rat", "cpu-wolf-height"):
        scenario = json.loads((scenarios / f"{name}.json").read_text())
        assert "hunters_post" in scenario["excluded_buildings"]
        assert "hunters_post" not in next(t for t in commands.openai_tools(scenario)
                                          if t["function"]["name"] == "build")["function"]["parameters"]["properties"]["building"]["enum"]
    arnon = json.loads((scenarios / "cpu-saladin-arnon.json").read_text())
    assert "hunters_post" not in arnon.get("excluded_buildings", [])
