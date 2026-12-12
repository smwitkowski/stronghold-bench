import struct
from types import SimpleNamespace
from unittest.mock import mock_open

import pytest

from bridge import view
from bridge.errors import GameError
from bridge.view import ascii_map, redact_state


@pytest.mark.parametrize("bounds", [
    (None, 0, 2, 2),
    (0, False, 2, 2),
    (0, 0, 2.0, 2),
    (0, 0, 2, "2"),
])
def test_ascii_map_requires_four_strict_integers_for_explicit_bounds(bounds):
    with pytest.raises(GameError, match="supply all four integer map bounds"):
        ascii_map(None, None, None, *bounds)


@pytest.mark.parametrize("bounds", [(401, 0, 400, 2), (0, 4, 2, 3)])
def test_ascii_map_rejects_reversed_bounds_before_clipping(bounds):
    with pytest.raises(GameError, match="map bounds are reversed"):
        ascii_map(None, None, None, *bounds)


def test_ascii_map_clips_inclusive_bounds_and_renders_in_row_order():
    class Terrain:
        def char(self, x, y, names, view_version):
            return names[x, y]

    names = {(0, 398): "a", (1, 398): "b", (0, 399): "c", (1, 399): "d"}
    assert ascii_map(Terrain(), None, names, x0=-3, y0=398, x1=1, y1=405) == "ab\ncd"


def test_camera_from_game_keeps_first_center_and_all_duplicate_positions(monkeypatch):
    terrain = SimpleNamespace(row_lo=[0, 2] + [4] * 398, row_hi=[2] + [4] * 399,
                              row_start=[-5, 1] + [4] * 398)
    world = SimpleNamespace(i32=lambda pid, addr: 0, Terrain=lambda pid: terrain)
    monkeypatch.setattr(view, "_world", lambda: world)
    grid = [-1] * 80200
    grid[:3] = [0, 1, 4]  # First row, including an unmapped tile.
    grid[399:402] = [0, 2, 3]  # Last two cells of the wider odd row, then the next row.
    data = struct.pack("<80200i", *grid)
    monkeypatch.setattr(view, "open", mock_open(read_data=data), raising=False)

    camera = view.Camera.from_game(SimpleNamespace(pid=1), (5, 0))
    assert camera.info() == {"center": [5, 0], "rows": [[0, 5, 6], [1, 2, 2]]}
    assert camera.look(1, 1) == {"center": [1, 1], "rows": [[0, 5, 5], [1, 1, 1]]}


def test_camera_look_merges_sparse_grid_cells_into_inclusive_world_rows():
    # Grid order need not match the order of either world coordinate.
    at = {(0, 0): (8, 7), (0, 1): (2, 7), (1, 0): (5, 3),
          (2, 0): (12, 7), (2, 1): (6, 7)}
    camera = view.Camera({xy: rc for rc, xy in at.items()}, at, (5, 3))
    assert camera.info() == {"center": [5, 3], "rows": [[3, 5, 5], [7, 2, 12]]}
    assert all(camera.contains(x, 7) for x in (2, 4, 12))
    assert not camera.contains(1, 7) and not camera.contains(13, 7)


def test_camera_look_replaces_previous_region_at_map_edge():
    at = {(y, x): (x, y) for y in range(100) for x in range(100)}
    camera = view.Camera({xy: rc for rc, xy in at.items()}, at, (50, 50))
    assert camera.contains(50, 50)
    assert camera.look(0, 0) == {"center": [0, 0], "rows": [[y, 0, 15] for y in range(40)]}
    assert not camera.contains(50, 50)


class Camera:
    def contains(self, x, y):
        return x < 100

    def info(self):
        return {}


def test_visible_enemies_push_own_units_over_detail_limit():
    own = [{"id": i, "owner": 1, "type": "worker", "x": 1, "y": 2} for i in range(99)]
    visible = {"id": 101, "owner": 2, "type": 1, "x": 10, "y": 10, "hp": 20}
    hidden = {**visible, "id": 102, "x": 200}
    state = {"units": [*own, hidden]}
    detail = redact_state(state, 1, Camera(), [visible, hidden], [], {1: "worker"}, set())
    assert detail["units"][:-1] == own
    assert detail["units"][-1] == {"id": 101, "owner": 2, "type": "worker", "x": 10, "y": 10, "health": 100}
    detail["units"][0]["x"] = 50
    assert own[0]["x"] == 1

    grouped = redact_state(state, 1, Camera(), [visible, {**hidden, "x": 10}], [], {1: "worker"}, set())
    assert grouped["units"] == []
    assert grouped["unit_count"] == 101
    assert grouped["unit_groups"][0]["unit_ids"] == list(range(99))
    assert [u["id"] for u in grouped["enemy"]["units"]] == [101, 102]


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
