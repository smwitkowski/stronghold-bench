#!/usr/bin/env python3
"""Run signed mirrored stress matches and strictly replay each twice."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk"))
import mvm_league as league
from mvm_bots import SoakBot


def refusal_counts(entries):
    counts = dict.fromkeys(("gold", "peasants", "horses", "placement", "other"), 0)
    for entry in entries:
        result = entry.get("result")
        if entry.get("kind") != "command" or not isinstance(result, dict) or result.get("ok") is not False:
            continue
        error = str(result.get("error", "")).lower()
        if "gold" in error:
            category = "gold"
        elif "peasant" in error:
            category = "peasants"
        elif "horse" in error:
            category = "horses"
        elif any(word in error for word in ("tile", "placement", "site", "free", "building in the way")):
            category = "placement"
        else:
            category = "other"
        counts[category] += 1
    return counts


def dry_run():
    class Fake:
        def __init__(self, player):
            self.player = player
            self.calls = []
        def state(self):
            return {"buildings": [{"type": "keep", "x": 100, "y": 100}], "units": []}
        def find_sites(self, *args, **kwargs):
            return [{"x": 110, "y": 110}]
        def __getattr__(self, name):
            def call(*args):
                self.calls.append((name, args))
            return call
    calls = []
    for player in (1, 2):
        game = Fake(player)
        bot = SoakBot(player)
        bot.step(game)
        assert len(game.calls) == 12 and len(bot.pending) == 12
        bot.resolved({"results": [{"ok": True}] * 12})
        calls.append(game.calls)
    assert calls[0] == calls[1]
    assert {name for name, _ in calls[0]} >= {"build", "build_wall", "trade", "recruit", "move", "attack"}
    sample = [{"kind": "command", "result": {"ok": False, "error": error}}
              for error in ("cost 100 gold", "needs an idle peasant", "needs a horse",
                            "tile is not free", "you need a market")]
    assert refusal_counts(sample) == dict.fromkeys(("gold", "peasants", "horses", "placement", "other"), 1)
    print("MVM-SOAK DRY-RUN PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--scenario", default="mvm-ltn-v4")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run:
        dry_run()
        return
    if args.runs < 1:
        parser.error("--runs must be positive")
    env = dict(os.environ)
    image = env.get("BENCH_IMAGE", "crusader-base:1.41")
    key = secrets.token_hex(32)
    launcher = league.DockerLauncher("r1soak")
    rows = [dict(match_id=f"r1soak-{n}", unit_id=f"r1soak-{n}", seed=n,
                 scenario=args.scenario, p1="soak", p2="soak") for n in range(1, args.runs + 1)]
    passed = 0
    with tempfile.TemporaryDirectory(prefix="r1soak-") as tmp, ThreadPoolExecutor(max_workers=6) as pool:
        directory = Path(tmp)
        (directory / "logs").mkdir()
        def play(row):
            result, entries = league.play_match(row, launcher, key, env)
            (directory / "logs" / (row["match_id"] + ".jsonl")).write_text(
                "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in entries))
            result.update(image=image, replay_env={name: env.get(name) for name in ("BENCH_DRAW_EVERY", "BENCH_NO_CHARGE")})
            return result, refusal_counts(entries)
        def replay(row):
            try:
                league.replay_match(row, directory, key, launcher)
                return "REPLAY-SAME"
            except Exception as exc:
                return f"REPLAY-DIFF {type(exc).__name__}: {exc}"
        # Bound queued plays so replays are not starved by a large run count.
        from concurrent.futures import wait, FIRST_COMPLETED
        remaining = iter(rows)
        games = {}
        for _ in range(min(3, len(rows))):
            row = next(remaining)
            games[pool.submit(play, row)] = row
        replay_futures = {}
        records = {}
        while games:
            done, _ = wait(games, return_when=FIRST_COMPLETED)
            for future in done:
                row = games.pop(future)
                try:
                    result, counts = future.result()
                    records[row["match_id"]] = (result, counts)
                    replay_futures[row["match_id"]] = [pool.submit(replay, result) for _ in range(2)]
                except Exception as exc:
                    print(f"{row['match_id']} FAIL {type(exc).__name__}: {exc}", flush=True)
                next_row = next(remaining, None)
                if next_row is not None:
                    games[pool.submit(play, next_row)] = next_row
        for match_id, (row, counts) in records.items():
            replay_results = [future.result() for future in replay_futures[match_id]]
            ok = (all(counts[k] >= 1 for k in ("gold", "peasants", "horses", "placement"))
                  and all(x == "REPLAY-SAME" for x in replay_results)
                  and (row["scenario"] != "mvm-ltn-v4" or
                       (row["reason"] == "tick cap" and row["winner"] is None)))
            passed += ok
            print(f"{match_id} reason={row['reason']} winner={row['winner']} refusals={json.dumps(counts, sort_keys=True)} {'PASS' if ok else 'FAIL'}", flush=True)
            for i, result in enumerate(replay_results, 1):
                print(f"{match_id} replay {i}: {result}", flush=True)
    print(f"MVM-SOAK {'PASS' if passed == args.runs else 'FAIL'} {passed}/{args.runs}")
    if passed != args.runs:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
