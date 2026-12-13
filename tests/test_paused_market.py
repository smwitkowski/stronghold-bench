"""A market queued in a paused turn reserves its site and stock, but cannot trade until it exists."""
import copy
import struct
from contextlib import contextmanager
from unittest.mock import mock_open

import pytest

import bridge.game as module
from bridge.errors import GameError
from bridge.referee import MatchReferee


class PausedGame(module.Game):
    tick = 0
    budget = None
    game_over = None
    realtime = finished = rt_runout = menu = False
    _mvm_paused = True
    level = 5

    def __init__(self):
        self.reservations = module.ReservationOverlay()
        self._reserved = self.reservations.resources
        self.effect_buffer = module.EffectBuffer()
        self._mvm_trade_pending = []
        self._stock_snapshot = {
            1: dict(gold=100, wood=10, stone=3, iron=0, pitch=0),
            2: dict(gold=210, wood=50, stone=8, iron=0, pitch=0),
        }
        self._peasants_snapshot = {1: 3, 2: 6}
        self._horses_snapshot = {1: 2, 2: 1}
        self._base_buildings_snapshot = [{"owner": p, "type": "stockpile"} for p in (1, 2)]
        self.decorations, self.building_names = {}, ["market"]
        self._pending, self._pending_walls = [], []
        terrain = self._terrain_snapshot = module.Terrain.__new__(module.Terrain)
        terrain.tile = lambda x, y: 0
        terrain.free = lambda i: True
        terrain.height = [0]

    def pins(self):
        return {}

    def _room(self, player, resource):
        return 100


@contextmanager
def paused_match(tmp_path, monkeypatch, player):
    table = {
        module.PRICES + 8 * module.GOODS["wood"]: 20,
        module.PRICES + 8 * module.GOODS["wood"] + 4: 10,
        module.TRADEABLE + 4 * module.GOODS["wood"]: 1,
        # Only the other seat already owns a working market.
        module.MARKET_ID + module.STRIDE * (2 - player): 1,
    }
    monkeypatch.setattr(module, "i32", lambda pid, addr: table.get(addr, 0))
    monkeypatch.setattr(module, "game_refuses", lambda *args, **kw: None)
    costs = mock_open(read_data=struct.pack("<5i", 5, 0, 0, 0, 0))
    monkeypatch.setattr(module, "open", costs, raising=False)
    game = PausedGame()
    ref = MatchReferee(game, {}, 2, b"fixture", tmp_path)
    game.pid = 0  # Deferred effects are never flushed in this fixture.
    try:
        yield ref
    finally:
        ref.log.close()


@pytest.mark.parametrize("player", [1, 2])
def test_queued_market_does_not_enable_trade_or_consume_rejected_order(tmp_path, monkeypatch, player):
    buy = {"good": "wood", "qty": 5}
    with paused_match(tmp_path, monkeypatch, player) as ref:
        game = ref.game
        with pytest.raises(GameError, match="need a market"):
            ref.call(player, "trade", buy)
        receipt = ref.call(player, "build", {"building": "market", "x": 12, "y": 12})
        assert receipt == {"queued": True, "queue_order": 0}
        assert game._pending == [("market", 12, 12, player)]
        reserved = copy.deepcopy(game._reserved)
        assert reserved == {player: {"wood": 5, "stone": 0, "gold": 0, "iron": 0, "pitch": 0}}
        # The footprint is occupied immediately, even though the market can't trade yet.
        with pytest.raises(GameError, match="taken by a queued market"):
            ref.call(player, "build", {"building": "market", "x": 16, "y": 16})
        with pytest.raises(GameError, match="need a market"):
            ref.call(player, "trade", buy)
        # Neither refusal queued anything or touched the reservations.
        assert game._reserved == reserved
        assert len(ref.queues[player]) == 1
        assert game._pending == [("market", 12, 12, player)]
        assert not game._mvm_trade_pending
        # The other seat trades normally, without touching this seat's reservations.
        other = 3 - player
        assert ref.call(other, "trade", buy) == {"queued": True, "queue_order": 0}
        assert game._reserved[player] == reserved[player]
        assert game._reserved[other] == {"gold": 20, "wood": -5}
        assert [e["player"] for e in game._mvm_trade_pending] == [other]
        assert len(ref.queues[player]) == 1 and len(ref.queues[other]) == 1
