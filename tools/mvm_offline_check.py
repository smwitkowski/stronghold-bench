"""Offline checks for match referee pure logic; no game or network needed."""
import copy
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import mvm_view
from mvm_logic import first_player, order_cap, own_half, redact_view, score_result, sign_entry, transcript, verify_chain


def check_actual_view():
    class FakeTerrain:
        def __init__(self, pid):
            self.pid = pid

        def char(self, x, y, names):
            # Match Terrain.char's own-name / anonymous-building contract.
            ids = {(0, 0): 10, (1, 0): 20}
            ident = ids.get((x, y))
            return {"keep": "K", "market": "M"}.get(names.get(ident), "B") if ident else "."

    class Game:
        pid = 7
        bt_names = {}

    entities = [{"id": 10, "owner": 1, "type": "keep"},
                {"id": 20, "owner": 2, "type": "market"}]
    with patch.object(mvm_view, "Terrain", FakeTerrain), patch.object(mvm_view, "buildings", return_value=entities):
        p1, p2 = mvm_view.game_map(Game(), 1), mvm_view.game_map(Game(), 2)
    assert len(p1.splitlines()) == 400 and all(len(row) == 400 for row in p1.splitlines())
    assert p1.splitlines()[0][:3] == "KB." and p2.splitlines()[0][:3] == "BM."

    class Camera:
        def contains(self, x, y):
            return x < 5
        def info(self):
            return {"center": [0, 0]}

    raw_units = [{"id": 51, "owner": 2, "type": 7, "x": 1, "y": 1, "hp": 10},
                 {"id": 99, "owner": 2, "type": 7, "x": 12, "y": 13, "hp": 10}]
    raw_buildings = [{"id": 20, "owner": 2, "type": "market", "x": 1, "y": 1, "hp": 10, "max_hp": 10}]
    view = mvm_view.redact_state({"gold": 9, "enemy_gold": 123, "units": []}, 1, Camera(),
                                 raw_units, raw_buildings, {7: "archer"}, {20})
    assert [u["id"] for u in view["units"]] == [51]
    assert view["minimap"] == [[12, 12, 2]] and "99" not in str(view)
    assert view["enemy"]["buildings"][0]["id"] == 20 and "enemy_gold" not in view
    hidden = mvm_view.redact_state({}, 1, Camera(), raw_units, raw_buildings, {7: "archer"}, set())
    assert not hidden["enemy"]["buildings"]

    visible = mvm_view.look_result(Camera(), raw_units, raw_buildings, {7: "archer"}, {20})
    assert set(visible) == {"center", "units", "buildings"} and "rows" not in str(visible)
    assert [u["id"] for u in visible["units"]] == [51]
    assert visible["units"][0]["health"] == 100 and "hp" not in visible["units"][0]
    assert visible["buildings"][0]["health"] == 100 and "hp" not in visible["buildings"][0]
    assert not mvm_view.look_result(Camera(), raw_units, raw_buildings, {7: "archer"}, set())["buildings"]


def main():
    check_actual_view()
    assert [order_cap(t) for t in (1, 25, 34, 100, 200)] == [2, 2, 3, 6, 12]
    assert own_half((2, 1), (0, 0), (10, 0)) and not own_half((6, 1), (0, 0), (10, 0))
    assert own_half((5, 0), (0, 0), (10, 0))
    assert [first_player(42, n) for n in range(4)] == [1, 2, 1, 2]
    assert first_player(43, 0) == 2
    key = b"offline-only-key"
    one = sign_entry(key, {"kind": "command", "player": 1, "args": {"x": 1}})
    two = sign_entry(key, {"kind": "command", "player": 2}, one["mac"], 1)
    entries = [one, two]
    assert verify_chain(key, entries)
    altered = copy.deepcopy(entries)
    altered[0]["args"]["x"] = 2
    assert not verify_chain(key, altered) and not verify_chain(key, entries[::-1])
    assert len(transcript(entries, 1)) == 1 and "mac" not in transcript(entries, 1)[0]
    state = {"players": {1: {"gold": 9}, 2: {"gold": 123}}, "units": [
        {"id": 1, "owner": 1, "x": 0, "y": 0, "type": "lord"},
        {"id": 2, "owner": 2, "x": 1, "y": 1, "type": "archer", "secret": 123},
        {"id": 3, "owner": 2, "x": 12, "y": 13, "type": "lord"}],
        "buildings": [{"id": 4, "owner": 2, "x": 20, "y": 20, "type": "keep"}], "score": 123}
    view = redact_view(state, 1, lambda x, y: x < 5)
    assert view["self"] == {"gold": 9} and len(view["units"]) == 2
    assert view["minimap"] == [[12, 12, 2]] and not view["buildings"]
    assert "123" not in str(view)
    assert score_result(100, 95) == "draw" and score_result(100, 94) == "p1"
    assert score_result(0, 0) == "draw" and score_result(5, 10) == "p2"
    print("MVM-OFFLINE PASS")


if __name__ == "__main__":
    main()
