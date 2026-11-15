"""Offline behaviour measure regressions; no game required."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
import gzip
import hashlib
import hmac

import mvm_behaviour as b


def cell(x, y):
    return (x - y + 8, x + y + 2)


def make(gap=None, gate=False, diagonal=False):
    rows = [[" "] * 20 for _ in range(20)]
    for x in range(7):
        for y in range(7):
            u, v = cell(x, y)
            rows[v][u:u + 2] = ".."
    ring = {(x, y) for x in range(2, 5) for y in range(2, 5) if x in (2, 4) or y in (2, 4)}
    if gap:
        ring.remove(gap)
    if diagonal:
        ring.remove((2, 2))  # corner gap touches the interior only diagonally
    for x, y in ring:
        u, v = cell(x, y)
        rows[v][u:u + 2] = "11"
    def building(bid, name, owner, xy):
        u, v = cell(*xy)
        return [bid, name, owner, u, v, [[v, u, u + 1]]]
    buildings = [building(1, "keep", 1, (3, 3)), building(2, "keep", 2, (0, 0))]
    if gate:
        buildings.append(building(3, "gatehouse", 1, gap))
    return ["".join(r) for r in rows], buildings


def sign(entries, key):
    prev = ""
    for seq, entry in enumerate(entries):
        entry.update(seq=seq, prev=prev)
        prev = hmac.new(key, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        entry["mac"] = prev
    return entries


def main():
    rows, buildings = make()
    assert b.enclosed(rows, buildings, 1)[0]
    rows, buildings = make(gap=(2, 3))
    assert not b.enclosed(rows, buildings, 1)[0]
    rows, buildings = make(gap=(2, 3), gate=True)
    assert b.enclosed(rows, buildings, 1)[0]
    rows, buildings = make(diagonal=True)
    assert b.enclosed(rows, buildings, 1)[0]
    # Add a blocked ring around all land, as on the real map.
    def blocked_border(rows):
        grid = [list(row) for row in rows]
        for x in range(-1, 8):
            for y in range(-1, 8):
                if x in (-1, 7) or y in (-1, 7):
                    u, v = cell(x, y)
                    grid[v][u:u + 2] = "##"
        return ["".join(row) for row in grid]
    closed, buildings = make()
    assert b.enclosed(blocked_border(closed), buildings, 1)[0]
    opened, buildings = make(gap=(2, 3))
    is_closed, sources = b.enclosed(blocked_border(opened), buildings, 1)
    assert not is_closed and sources > 0
    sealed = [row.replace(".", "#") for row in blocked_border(opened)]
    try:
        b.enclosed(sealed, buildings, 1)
        raise AssertionError("empty source set accepted")
    except ValueError as exc:
        assert "no walkable enclosure flood sources" in str(exc)
    assert set(b.neighbors(cell(3, 3))) == {cell(2, 3), cell(4, 3), cell(3, 2), cell(3, 4)}
    assert b.first_damage({"frames": [[0, [[1, "lord", 2, 0, 0, 100]]], [20, [[1, "lord", 2, 0, 0, 99]]]],
                           "buildings": [[0, buildings]], "building_hp": [[0, [[2, 100, 100]]]]}, 2) == 20
    unknown = buildings + [[9, "unrecognized", 1, 0, 0, []]]
    try:
        b.snapshot({"buildings": [[0, unknown]], "terrain_layers": [[0, rows]], "economy": [[0, {"1": {"population": 1, "gold": 2}}]]}, 1, 0)
        raise AssertionError("unknown building accepted")
    except ValueError as e:
        assert "unknown building" in str(e)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); run = root / "league" / "demo"; (run / "logs").mkdir(parents=True)
        (run / "log.key").write_text("secret")
        (run / "results.jsonl").write_text(json.dumps({"match_id":"test", "p1":"castle", "p2":"other"}) + "\n")
        entries = sign([{"kind":"slice", "slice":0, "ticks_run":5000, "fingerprint":"a", "match_over":False},
                        {"kind":"command", "player":1, "slice":1, "cmd":"attack", "result":{"ok":True}},
                        {"kind":"slice", "slice":1, "ticks_run":100, "fingerprint":"b", "match_over":True}], b"secret")
        (run / "logs" / "test.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
        tel = {"buildings":[[0, buildings]], "terrain_layers":[[0,rows]],
               "economy":[[0,{"1":{"population":10,"gold":30},"2":{"population":11,"gold":40}}],
                          [5000,{"1":{"population":12,"gold":20},"2":{"population":13,"gold":10}}]],
               "frames":[[0,[[4,"lord",2,0,0,100]]],[20,[[4,"lord",2,0,0,90]]]],
               "building_hp":[[0,[[1,100,100],[2,100,100]]],[5000,[[1,100,100],[2,90,100]]]]}
        telemetry = root / "telemetry"; telemetry.mkdir()
        with gzip.open(telemetry / "test.telemetry.json.gz", "wt") as f: json.dump(tel, f)
        cmd = [sys.executable, str(Path(__file__).with_name("mvm_behaviour.py")), "--run", "demo", "--dir", str(root / "league"), "--telemetry", str(telemetry), "--expect-enclosed", "castle"]
        result = subprocess.run(cmd, text=True, capture_output=True, check=True)
        lines = result.stdout.splitlines(); first = json.loads(lines[0])
        assert first["first_accepted_attack_tick"] == 5000 and first["first_opponent_observed_hp_loss_tick"] == 20
        assert first["at_4800"]["gold"] == 30 and lines[-1] == "ENCLOSURE-CHECK PASS"
        assert first["at_4800"]["sources"] > 0 and first["end"]["sources"] > 0
        print(result.stdout, end="")
    print("MVM-BEHAVIOUR-CHECK PASS")


if __name__ == "__main__":
    main()
