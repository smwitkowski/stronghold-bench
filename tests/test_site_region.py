"""Exact home-half row bounds select the same tiles as the per-tile predicate, on the whole 400x400 map."""
from types import SimpleNamespace as NS

import pytest

from bridge import memory, referee
from bridge.referee import MatchReferee, _site_region, match_own_half


def scanned_region(keeps, player):
    """The per-tile scan the referee ran before exact bounds."""
    region = {}
    for y in range(400):
        xs = [x for x in range(400) if match_own_half(keeps, player, x, y)]
        if xs:
            region[y] = (xs[0], xs[-1])
    return region


KEEPS = [
    ((100, 100), (300, 100)),  # Horizontal axis, integer tie column at x=200.
    ((300, 100), (100, 100)),  # Reversed horizontal axis.
    ((10, 10), (11, 10)),      # Adjacent keeps, no integer ties.
    ((0, 0), (399, 399)),      # Diagonal corner to corner, ties on the anti-diagonal.
    ((399, 0), (0, 399)),      # Reversed diagonal.
    ((80, 90), (295, 300)),
    ((300, 10), (277, 389)),   # Reversed x, increasing y.
    ((15, 20), (15, 380)),     # Vertical axis (dx = 0), tie row at y=200.
    ((15, 380), (15, 20)),     # Reversed vertical axis.
    ((200, 7), (200, 8)),      # Vertical axis, no integer ties.
    ((35, 40), (35, 40)),      # Same tile: every tile ties, both seats own the map.
]


@pytest.mark.parametrize("a,b", KEEPS)
def test_bounds_select_exactly_the_predicates_tiles_for_both_seats(a, b):
    keeps = {1: a, 2: b}
    owned = {}
    for player in (1, 2):
        region = _site_region(keeps, player)
        assert region == scanned_region(keeps, player)
        owned[player] = {(x, y) for y, (lo, hi) in region.items() for x in range(lo, hi + 1)}
        assert owned[player] == {(x, y) for y in range(400) for x in range(400) if match_own_half(keeps, player, x, y)}
    # Every tile belongs to a seat; the shared ones are exactly the ties.
    assert owned[1] | owned[2] == {(x, y) for y in range(400) for x in range(400)}
    ties = {(x, y) for x, y in owned[1] & owned[2]
            if (x-a[0])**2 + (y-a[1])**2 == (x-b[0])**2 + (y-b[1])**2}
    assert owned[1] & owned[2] == ties


@pytest.mark.parametrize("building,peace,restricted", [("hovel", 0, True), (sorted(memory.SIEGE_ENGINES)[0], 0, False),
                                                       (sorted(memory.SIEGE_ENGINES)[0], 10, True)])
def test_referee_region_restriction_and_probe_budget_unchanged(tmp_path, monkeypatch, building, peace, restricted):
    keeps = {1: (80, 90), 2: (295, 300)}
    calls, scans = [], []
    # The referee must use the exact bounds, not the 400x400 per-tile scan (320,000 predicate calls for two seats).
    monkeypatch.setattr(referee, "match_own_half", lambda *a: scans.append(a) or match_own_half(*a))
    world = NS(tick=0, budget=600, keeps=keeps,
               find_sites=lambda building, probe_limit="legacy", region=None, **kw: calls.append((probe_limit, region)))
    ref = MatchReferee(world, {"peace_ticks": peace}, 1, b"fixture", tmp_path)
    try:
        for player in (1, 2):
            ref.call(player, "find_sites", {"building": building})
    finally:
        ref.log.close()
    expected = [(None, scanned_region(keeps, p)) if restricted else ("legacy", None) for p in (1, 2)]
    assert calls == expected
    assert not scans
