"""End-to-end offline why-page fixture, using only synthetic signed inputs."""
import gzip
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "mvm_why.py"
SOL, LUNA = "codex/gpt-6.1-sol", "codex/gpt-6-luna"
KEY = b"offline-fixture-key"


def jsonl(path, rows):
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))


def signed(entries):
    prev = ""
    for seq, entry in enumerate(entries):
        entry.update(seq=seq, prev=prev)
        prev = hmac.new(KEY, json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        entry["mac"] = prev
    return entries


def fixture(root):
    league, telemetry, cdx = root / "league", root / "telemetry", root / "cdx"
    cdx.mkdir()
    for run in ("cdx-h2h", "cdx-peace"):
        directory, tel_dir = league / run, telemetry / run
        (directory / "logs").mkdir(parents=True)
        tel_dir.mkdir(parents=True)
        (directory / "log.key").write_bytes(KEY)
        (cdx / (run + ".log")).write_text("")
        rows, trace = [], []
        for sol in (1, 2):
            match = f"{run}-s1-{'sol' if sol == 1 else 'luna'}-p1"
            names = {sol: SOL, 3-sol: LUNA}
            peace = run == "cdx-peace"
            end = 6000 if peace else 5000 + sol * 100
            winner = None if peace else sol
            row = dict(match_id=match, seed=1, p1=names[1], p2=names[2], winner=winner,
                       reason="tick limit" if peace else "lord dead", ticks=end,
                       scenario="mvm-ltn-peace-v4" if peace else "mvm-ltn-v4",
                       orders={}, model_settings={}, image="fixture")
            rows.append(row)
            entries = [dict(kind="mvm_start", input_history_complete=True)]
            for seat in (1, 2):
                entries.append(dict(kind="input", cmd="end_turn", player=seat, slice=0, args={"max_ticks":end}))
                commands = [("recruit", {"unit": "archer" if peace else ("assassin" if seat == sol else "slave"), "count": 6}, {"ok": True, "gold": -360}),
                            ("trade", {"resource": "wood", "amount": 20}, {"ok": True, "gold": -100}),
                            ("attack", {"unit_ids": [seat * 100 + 1]}, {"ok": True}),
                            ("move", {"unit_ids": [seat]}, {"ok": True})]
                for i, (cmd, args, result) in enumerate(commands):
                    entries.append(dict(kind="command", player=seat, slice=0, tick=100 + i * 200 + seat * 20,
                                        cmd=cmd, args=args, result=result))
            entries.append(dict(kind="slice", slice=0, ticks_run=end, fingerprint="fixture", match_over=True))
            jsonl(directory / "logs" / (match + ".jsonl"), signed(entries))
            for seat in (1, 2):
                for turn, tick in enumerate((0, 400, 1200, 3000, end), 1):
                    trace.append(dict(match_id=match, model=names[seat], player=seat, turn=turn,
                                      saw={"state": {"tick":tick}}, exchange=[],
                                      note=f"Player {seat} turn {turn} considers the field and gives orders."))
            buildings = [[1,"keep",1,6,6,[[6,6,7]]], [2,"keep",2,14,14,[[14,14,15]]],
                         [3,"hovel",1,4,4,[[4,4,5]]], [4,"hovel",2,16,16,[[16,16,17]]]]
            grid = ["." * 24 for _ in range(24)]
            frames = []
            for tick in (0, 1200, 3000, 4800, end):
                units = [[1,"lord",1,6,6,100], [2,"lord",2,14,14,100]]
                if tick >= 3000 and not peace:
                    units[2-sol][5] = 60 if tick < end else 0
                if tick >= 1200:
                    for seat in (1, 2):
                        units += [[seat*100+i, "archer", seat, 12 if seat == 1 else 8, 12 if seat == 1 else 8, 100] for i in range(1, 7)]
                frames.append([tick, units])
            economy = [[t, {str(p): {"population": 20 + p, "gold": (100 if p == sol else 1200)} for p in (1,2)}] for t in (0, 4800, end)]
            tel = dict(meta=dict(match_id=match, p1=SOL if sol == 1 else LUNA, p2=LUNA if sol == 1 else SOL,
                                 winner=winner, reason=row["reason"], ticks=end), grid=grid,
                       frames=frames, buildings=[[0,buildings]], terrain_layers=[[0,grid]], economy=economy,
                       building_hp=[[0,[[1,100,100],[2,100,100]]]])
            with gzip.open(tel_dir / (match + ".telemetry.json.gz"), "wt") as f:
                json.dump(tel, f)
        jsonl(directory / "results.jsonl", rows)
        jsonl(directory / "trace.jsonl", trace)
    return league, telemetry, cdx


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        league, telemetry, cdx = fixture(root)
        flags = ["--league-root", str(league), "--telemetry-root", str(telemetry), "--cdx-root", str(cdx)]
        out = root / "out"
        out.mkdir()
        page = out / "mvm-why.html"
        def run(*args):
            result = subprocess.run([sys.executable, str(TOOL), *args, *flags], text=True, capture_output=True)
            print(result.stdout, end="")
            if result.returncode:
                print(result.stderr, file=sys.stderr)
                raise AssertionError(f"command {args} exited {result.returncode}")
            return result.stdout
        run("reports", "--out-dir", str(out / "reports"))
        run("build", "--out", str(page))
        first = page.read_bytes()
        import re
        def payload():
            match = re.search(r'<script id="why-data" type="application/json">(.*?)</script>', page.read_text(), re.S)
            assert match, "missing page data"
            return json.loads(match.group(1))
        first_gold = payload()["v4.sol.gold_early.median"]
        assert "WHY-CHECK PASS" in run("check", "--page", str(page))
        run("build", "--out", str(page))
        assert page.read_bytes() == first, "rebuild changed page bytes"
        assert "TAMPER-CAUGHT 2/2" in run("check", "--page", str(page), "--tamper-number", "--tamper-digit")

        # Mutate source telemetry and ensure rebuilding changes a recomputed value.
        match = "cdx-h2h-s1-sol-p1"
        path = telemetry / "cdx-h2h" / (match + ".telemetry.json.gz")
        with gzip.open(path, "rt") as f:
            tel = json.load(f)
        for tick, economy in tel["economy"]:
            if tick >= 4800:
                economy["1"]["gold"] += 400
        with gzip.open(path, "wt") as f:
            json.dump(tel, f)
        run("build", "--out", str(page))
        assert page.read_bytes() != first, "telemetry mutation did not change rebuilt page"
        assert payload()["v4.sol.gold_early.median"] == first_gold + 200
        assert "WHY-CHECK PASS" in run("check", "--page", str(page))

        # No eligible typical game must not crash source collection.
        import argparse
        import mvm_why
        results = league / "cdx-h2h" / "results.jsonl"
        rows = [json.loads(line) for line in results.read_text().splitlines()]
        for row in rows:
            row["winner"] = None
        jsonl(results, rows)
        for path in (league / "cdx-peace" / "logs").glob("*.jsonl"):
            entries = [json.loads(line) for line in path.read_text().splitlines()]
            entries = [dict(e) for e in entries if not (e.get("kind") == "command" and e.get("cmd") == "attack")]
            for entry in entries:
                for field in ("seq", "prev", "mac"):
                    entry.pop(field, None)
            jsonl(path, signed(entries))
        data = mvm_why.collect(argparse.Namespace(league_root=league, telemetry_root=telemetry, cdx_root=cdx))
        assert data["picks"]["v4"] is None and data["picks"]["peace"] is None
    print("MVM-WHY-CHECK PASS")


if __name__ == "__main__":
    main()
