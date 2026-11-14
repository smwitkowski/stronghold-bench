#!/usr/bin/env python3
"""Offline checks for per-order MVM trade completion accounting."""
import re
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as rg


def check_unique_hook_sites(source):
    # Resolve named direct jump patches and the sites passed to market_hook.
    constants = dict(re.findall(r"local\s+(\w+)\s*=\s*(0x[0-9A-Fa-f]+)", source))
    sites = re.findall(r"core\.writeCode\(\s*(\w+)\s*,\s*bytes\(0xE9", source)
    sites += re.findall(r"(?<!function )market_hook\(\s*(0x[0-9A-Fa-f]+|\w+)\s*,", source)
    addresses = [int(constants.get(site, site), 16) for site in sites]
    assert len(addresses) == len(set(addresses)), "duplicate hook site"
    return addresses


module = Path(__file__).resolve().parents[1] / "bridge/ucp3/bench-bridge-0.1.0/init.lua"
source = module.read_text()
assert 0x00465EF0 in check_unique_hook_sites(source)
try:
    check_unique_hook_sites(source + "\nlocal DUPLICATE = 0x00465EF0\ncore.writeCode(DUPLICATE, bytes(0xE9))\n")
except AssertionError:
    pass
else:
    raise AssertionError("duplicate hook guard failed")


def run(before_value=0, buy_done=2, sell_done=0, sold_qty=None, duplicate=False):
    g = rg.Game.__new__(rg.Game)
    g.pid, g._mvm_paused = 1, True
    g._reserved, g._toggle_overlay = {}, {}
    g._buildings_snapshot = []
    g._snapshot_stock = lambda: None
    g._pending, g._pending_demolish, g._pending_walls = [], [], []
    g._mvm_trade_pending = [
        dict(player=1, good="wood", qty=10, resource=rg.GOODS["wood"], direction=0, lots=2, order=0),
        dict(player=1, good="wood", qty=5, resource=rg.GOODS["wood"], direction=0, lots=1, order=1),
        dict(player=2, good="wood", qty=-10, resource=rg.GOODS["wood"], direction=1, lots=1, order=0),
    ]
    if duplicate:
        g._mvm_trade_pending.append(dict(player=2, good="wood", qty=-10, resource=rg.GOODS["wood"], direction=1, lots=1, order=1))
    before = [[0]*288 for _ in range(3)]
    after = [[0]*288 for _ in range(3)]
    index = 32 + rg.GOODS["wood"]
    before[0][index] = before_value
    after[0][index] = (before_value + buy_done) & 0xffffffff
    after[1][64 + rg.GOODS["wood"]] = sell_done
    after[2][64 + rg.GOODS["wood"]] = 10 * sell_done if sold_qty is None else sold_qty
    g._mvm_trade_before = before
    events = []
    g._emit = lambda kind, **kw: events.append(dict(type=kind, **kw))
    with patch.object(rg, "trade_counters", return_value=after):
        g._resolve_pending()
    return [event for event in events if event["type"] != "trade_verified"]


a = run()
assert [(e["player"], e["_order"], e["completed"], e["lots"]) for e in a] == [(1, 1, 0, 1), (2, 0, 0, 1)]
assert a[0]["reason"] == "the game did not complete this trade: 0 of 1 lots"
assert run() == a
assert run(0xffffffff, 3, 1) == []
assert run(0, 1, 1)[0]["completed"] == 1
mismatch = run(0, 3, 1, sold_qty=5)
assert len(mismatch) == 1 and mismatch[0]["sold_qty"] == 5
ambiguous = run(0, 3, 2, sold_qty=20, duplicate=True)
assert len(ambiguous) == 2 and all("cannot be attributed" in event["reason"] for event in ambiguous)
assert all("sold_qty" not in event for event in ambiguous)
try:
    run(0, 4, 0)
except rg.RealGameError:
    pass
else:
    raise AssertionError("counter excess was not rejected")
import unittest
from mvm_snapshot_check import TradeGranaryChecks
suite = unittest.TestSuite([TradeGranaryChecks("test_food_buy_requires_owned_starting_granary_in_mvm_only")])
if not unittest.TextTestRunner(verbosity=0).run(suite).wasSuccessful():
    raise SystemExit(1)
print("no-granary food buy refused")
print("undelivered trade reported; buy/sell and determinism checked")
print("MVM-TRADE PASS")
