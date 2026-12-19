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
    assert state["own_lord_id"] is None
    assert state["enemy_lord_id"] == 999
    assert [u["id"] for u in state["enemy_units"]] == [*range(200, 245), 999]
    assert state["enemy"]["units"][0]["id"] == 999
    assert len(state["enemy"]["units"]) == 40
    groups = state["enemy"]["unit_groups"]
    assert sum(g["count"] for g in groups) == 6
    assert all(g["owner"] == 2 for g in groups)
    assert 1000 not in [i for g in groups for i in g["unit_ids"]]
    assert state["enemy"]["walls"] == walls


def test_mirrored_unit_lists_across_grouping_and_fog():
    class Camera:
        def contains(self, x, y):
            return x < 100

        def info(self):
            return {}

    for player in (1, 2):
        enemy = 3 - player
        own = [dict(id=i, owner=player, type="lord" if i == 1 else "archer", x=2, y=5, hp=30)
               for i in range(1, 60)]
        live = [dict(id=i, owner=enemy, type=22, x=5, y=5, hp=30) for i in range(60, 101)]
        live.append(dict(id=101, owner=enemy, type=55, x=200, y=5, hp=300))
        for visible in (False, True):
            live[-1]["x"] = 5 if visible else 200
            state = redact_state({"units": own, "enemy_lord_id": 999}, player, Camera(), live,
                                 [], {22: "archer", 55: "lord"}, set())
            assert state["self_player"] == player and state["own_lord_id"] == 1
            assert state["own_units"] == own
            assert [u["id"] for u in state["enemy_units"]] == list(range(60, 101 + visible))
            assert all(u["owner"] == enemy and "hp" not in u for u in state["enemy_units"])
            if visible:
                assert state["enemy_lord_id"] == 101
                assert state["units"] == [] and state["unit_count"] == 101
                assert len(state["enemy"]["units"]) == 40
            else:
                assert "enemy_lord_id" not in state and state["minimap"] == [[200, 4, enemy]]
                assert state["units"] == own + state["enemy_units"]


def test_player_aliases_stay_out_of_signed_snapshot(monkeypatch):
    from bridge import game

    from types import SimpleNamespace

    raw = SimpleNamespace()
    raw._mvm_paused = True
    raw.pid, raw.tick, raw._months_done, raw.budget = 1, 0, 0, 12000
    raw.game_over = raw.lord_died = raw.vs_ai = raw.mission = False
    raw.allies, raw.bt_names = set(), {}
    monkeypatch.setattr(game, "read_state", lambda pid, player: dict(
        stock={"gold": 3000}, popularity=80, population=10, housing=12, tax=3,
        rations=2, month=1, year=1100))
    monkeypatch.setattr(game, "Terrain", lambda pid: None)
    monkeypatch.setattr(game, "units", lambda pid: [])
    monkeypatch.setattr(game, "buildings", lambda *args: [])
    monkeypatch.setattr(game, "idle_peasants", lambda pid, player: 0)
    snapshot = game.Game.state(raw, player=1)
    assert snapshot["units"] == []
    assert {"self_player", "own_units", "enemy_units", "own_lord_id", "enemy_lord_id"}.isdisjoint(snapshot)
