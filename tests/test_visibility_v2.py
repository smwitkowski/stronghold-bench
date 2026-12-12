from bridge.view import redact_state


class Camera:
    def contains(self, x, y):
        return x < 100

    def info(self):
        return {}


def test_large_army_keeps_visible_enemy_ids_and_groups_overflow():
    own = [{"id": i, "type": "archer", "owner": 1, "x": 1, "y": 1} for i in range(101)]
    enemies = [{"id": i, "type": 1, "owner": 2, "x": 10, "y": 10, "hp": 20} for i in range(200, 245)]
    enemies.append({"id": 300, "type": 1, "owner": 3, "x": 10, "y": 10, "hp": 20})
    enemies.append({"id": 999, "type": 2, "owner": 2, "x": 10, "y": 10, "hp": 100})
    enemies.append({"id": 1000, "type": 1, "owner": 2, "x": 200, "y": 10, "hp": 20})
    walls = [[2, 3, 2, "wall"]]
    state = redact_state({"units": own}, 1, Camera(), enemies, [], {1: "archer", 2: "lord"}, set(), walls=walls)
    assert state["units"] == []
    assert state["unit_count"] == 148
    assert state["enemy"]["units"][0]["id"] == 999
    assert len(state["enemy"]["units"]) == 40
    groups = state["enemy"]["unit_groups"]
    assert groups == [
        {"type": "archer", "owner": 2, "count": 6, "x": 10, "y": 10, "unit_ids": list(range(239, 245))},
        {"type": "archer", "owner": 3, "count": 1, "x": 10, "y": 10, "unit_ids": [300]},
    ]
    assert state["enemy"]["walls"] == walls


def test_own_groups_preserve_missing_positions_and_split_at_cell_boundaries():
    own = [{"id": i, "owner": 1, "type": "worker", "x": 0, "y": 0} for i in range(96)]
    own.extend([
        {"id": 100, "owner": 1, "type": "archer", "x": 8, "y": 7},
        {"id": 99, "owner": 1, "type": "archer", "x": 7, "y": 7},
        {"id": 98, "owner": 1, "type": "archer", "x": 2, "y": 4},
        {"id": 97, "owner": 1, "type": "archer", "x": 2},
        {"owner": 1, "type": "archer", "x": 0, "y": 0},
    ])
    state = redact_state({"units": own}, 1, Camera(), [], [], {}, set())
    assert state["unit_count"] == 101
    assert state["unit_groups"] == [
        {"type": "archer", "count": 1, "x": None, "y": None, "unit_ids": [97]},
        {"type": "archer", "count": 2, "x": 4, "y": 5, "unit_ids": [98, 99]},
        {"type": "archer", "count": 1, "x": 8, "y": 7, "unit_ids": [100]},
        {"type": "worker", "count": 96, "x": 0, "y": 0, "unit_ids": list(range(96))},
    ]
