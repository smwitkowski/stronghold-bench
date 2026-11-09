"""Offline checks for match referee pure logic; no game or network needed."""
import copy
from mvm_logic import first_player, order_cap, own_half, redact_view, score_result, sign_entry, transcript, verify_chain


def main():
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
