from bridge import game, memory, view


def test_attack_ground_stationary_does_not_move(monkeypatch):
    g = object.__new__(game.Game)
    g.pid = 1
    g._check_budget = lambda: None
    g._check = lambda cond, msg: None if cond else (_ for _ in ()).throw(ValueError(msg))
    g._own_army = lambda ids, player: {1: {"id": 1, "type": 40, "crew": 3}}
    g._unit_short = lambda unit_id, offset: 20
    g._select = lambda ids, player: 7
    g._drop_orders = lambda ids: None
    calls = []
    g._queue_command = lambda *args, **kwargs: calls.append(args)
    monkeypatch.setattr(game, "Terrain", lambda pid: type("T", (), {"tile": lambda self, x, y: 1})())
    g.attack_ground([1], 5, 6)
    assert [c[0] for c in calls] == [game.ATTACK]


def test_moat_is_visible():
    t = object.__new__(memory.Terrain)
    t.tile = lambda x, y: 0
    t.logic = [memory.L_MOAT | memory.L_LAND]
    t.building = [0]
    assert t.char(0, 0, {}) == "~"


def test_lord_health_uses_known_full_hp():
    camera = type("Camera", (), {"contains": lambda self, x, y: False, "info": lambda self: {}})()
    state = {"units": [{"id": 1, "owner": 1, "type": "lord", "hp": 35}]}
    result = view.redact_state(state, 1, camera, [], [], {10: "lord"}, set(), {10: 100})
    assert (result["lord_hp"], result["lord_max_hp"]) == (35, 100)
