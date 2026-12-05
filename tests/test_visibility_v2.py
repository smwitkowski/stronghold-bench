from bridge.view import redact_state


def test_large_army_keeps_visible_enemy_ids_and_groups_overflow():
    class Camera:
        def contains(self, x, y):
            return x < 100

        def info(self):
            return {}

    own = [{"id": i, "type": "archer", "owner": 1, "x": 1, "y": 1} for i in range(101)]
    enemies = [{"id": i, "type": 1, "owner": 2, "x": 10, "y": 10, "hp": 20} for i in range(200, 245)]
    enemies.append({"id": 999, "type": 2, "owner": 2, "x": 10, "y": 10, "hp": 100})
    enemies.append({"id": 1000, "type": 1, "owner": 2, "x": 200, "y": 10, "hp": 20})
    walls = [[2, 3, 2, "wall"]]
    state = redact_state({"units": own}, 1, Camera(), enemies, [], {1: "archer", 2: "lord"}, set(), walls=walls)
    assert state["units"] == []
    assert state["unit_count"] == 147
    assert state["enemy"]["units"][0]["id"] == 999
    assert len(state["enemy"]["units"]) == 40
    groups = state["enemy"]["unit_groups"]
    assert sum(g["count"] for g in groups) == 6
    assert all(g["owner"] == 2 for g in groups)
    assert 1000 not in [i for g in groups for i in g["unit_ids"]]
    assert state["enemy"]["walls"] == walls
