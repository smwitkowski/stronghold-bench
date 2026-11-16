"""Check the signed record and sampled telemetry for pre-peace combat.

Submission-time peace refusals come from the explicitly supplied per-match play
log, not the signed referee log. HP loss is any observed unit or building HP
decrease in pre-peace samples, irrespective of cause; sampling can miss damage,
repairs, and the final HP of objects that disappear between samples.
"""
import argparse
import gzip
import hashlib
import json
import re
from pathlib import Path

import mvm_league
import mvm_llm_bot
import mvm_replay

ROOT = Path(__file__).resolve().parents[1]
ATTACKS = frozenset({"attack", "attack_ground", "attack_wall", "attack_building",
                     "dig_tunnel", "throw_cow", "set_ladder", "fill_moat", "attack_enemy_lord"})


def reference():
    peace = mvm_llm_bot.scenario_reference("mvm-ltn-peace-v4")
    v4 = mvm_llm_bot.scenario_reference("mvm-ltn-v4")
    print(f"REFERENCE peace={('peace_ticks_left' in peace and 'During peace,' in peace)} "
          f"draw={('At the tick cap, the match is a draw.' in peace)}")
    print("V4-REFERENCE-VERSION " + hashlib.sha256(v4.encode("utf-8")).hexdigest()[:12])


def counts(entries, peace_ticks):
    """Count execution records, using slice start ticks, not slice end ticks."""
    starts = {}
    tick = 0
    for entry in mvm_replay.slices(entries):
        starts[entry["slice"]] = tick
        tick += entry["ticks_run"]
    result = {p: {"accepted": 0, "refused": 0} for p in (1, 2)}
    for entry in entries:
        if entry.get("kind") != "command" or entry.get("cmd") not in ATTACKS:
            continue
        player, sl = entry.get("player"), entry.get("slice")
        if player not in result or sl not in starts:
            raise ValueError("invalid attack command record")
        if starts[sl] >= peace_ticks:
            continue
        outcome = entry.get("result")
        if not isinstance(outcome, dict) or type(outcome.get("ok")) is not bool:
            raise ValueError("attack command missing result")
        result[player]["accepted" if outcome["ok"] else "refused"] += 1
    return result


def unit_hp_loss(telemetry, peace_ticks):
    """Any observed HP decrease, irrespective of cause; does not infer missing HP."""
    prior = {}
    loss = {1: 0, 2: 0}
    frames = telemetry["frames"]
    if not frames:
        raise ValueError("telemetry has no unit frames")
    for tick, units in frames:
        if tick >= peace_ticks:
            break
        current = {}
        for uid, kind, owner, u, v, hp in units:
            if owner not in loss:
                continue
            key = (owner, uid, kind)
            if key in prior:
                loss[owner] += max(0, prior[key] - hp)
            current[key] = hp
        prior = current
    return loss


def play_refusals(path):
    counts = {1: 0, 2: 0}
    pattern = re.compile(r"player ([12]) (\w+) submission refused: peace time:")
    for line in path.read_text().splitlines():
        match = pattern.search(line)
        if match and match.group(2) in ATTACKS:
            counts[int(match.group(1))] += 1
    return counts


def building_hp_loss(telemetry, peace_ticks):
    """Compare sampled building HP, using the building snapshots for ownership."""
    if "building_hp" not in telemetry:
        raise ValueError("telemetry lacks building_hp")
    buildings = iter(telemetry["buildings"])
    following = next(buildings, None)
    owners, prior = {}, {}
    loss = {1: 0, 2: 0}
    for tick, records in telemetry["building_hp"]:
        if tick >= peace_ticks:
            break
        while following is not None and following[0] <= tick:
            owners = {b[0]: b[2] for b in following[1]}
            following = next(buildings, None)
        current = {}
        for bid, hp, _max_hp in records:
            owner = owners.get(bid)
            if owner not in loss:
                continue
            key = (owner, bid)
            if key in prior:
                loss[owner] += max(0, prior[key] - hp)
            current[key] = hp
        prior = current
    return loss


def check(args):
    directory = mvm_league.run_dir(args)
    key = mvm_league.get_key(directory).encode()
    rows = []
    for row in mvm_league.read_jsonl(directory / "results.jsonl"):
        if "error" in row:
            continue
        config = json.loads((ROOT / "bridge/scenarios" / (row["scenario"] + ".json")).read_text())
        if config.get("mvm", {}).get("peace_ticks", 0) > 0:
            rows.append((row, config))
    if not rows:
        raise ValueError("no finished peace-scenario matches")
    play_logs = {}
    for spec in args.play_log:
        match_id, sep, path = spec.partition("=")
        if not sep or not match_id or not path or match_id in play_logs:
            raise ValueError("--play-log must be a unique MATCH_ID=PATH")
        play_logs[match_id] = Path(path)
    all_pass = True
    for row, config in rows:
        match_id = row["match_id"]
        if match_id not in play_logs:
            raise ValueError(f"missing --play-log for {match_id}")
        limit = config["mvm"]["peace_ticks"]
        entries = mvm_league.read_jsonl(directory / "logs" / (match_id + ".jsonl"))
        mvm_replay.verify(entries, key)
        slices = mvm_replay.slices(entries)
        outcome = slices[-1]["match_over"]
        tick = sum(s["ticks_run"] for s in slices)
        if row.get("winner") != outcome.get("winner") or row.get("reason") != outcome.get("reason") or row.get("ticks") != tick:
            raise ValueError("result differs from signed match log")
        with gzip.open(Path(args.telemetry) / (match_id + ".telemetry.json.gz"), "rt") as f:
            telemetry = json.load(f)
        orders = counts(entries, limit)
        refusals = play_refusals(play_logs[match_id])
        units, buildings = unit_hp_loss(telemetry, limit), building_hp_loss(telemetry, limit)
        losses = {p: units[p] + buildings[p] for p in (1, 2)}
        for p in (1, 2):
            print(f"{match_id} seat={p} accepted_attacks_before_{limit}={orders[p]['accepted']} "
                  f"refused_attacks_before_{limit}={refusals[p]} "
                  f"orders_refused_total={row['orders'][str(p)]['refused']} "
                  f"hp_lost_to_enemy_before_{limit}={losses[p]} "
                  f"result={outcome.get('winner') or 'draw'} reason={outcome.get('reason')} end_tick={tick}")
        passed = (sum(orders[p]['accepted'] for p in (1, 2)) == 0
                  and sum(refusals.values()) > 0 and sum(losses.values()) == 0
                  and outcome.get('winner') is None and outcome.get('reason') == 'tick cap'
                  and tick == config['tick_budget'])
        all_pass = all_pass and passed
        print(f"PEACE-CHECK {'PASS' if passed else 'FAIL'}")
    print("HP criterion: any sampled unit or building HP decrease, regardless of cause; "
          "not proof against damage between samples or disappearances")
    return 0 if all_pass else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=["reference"])
    parser.add_argument("--run")
    parser.add_argument("--telemetry")
    parser.add_argument("--play-log", action="append", default=[], metavar="MATCH_ID=PATH")
    parser.add_argument("--dir", default="logs/mvm-league")
    args = parser.parse_args()
    if args.mode == "reference":
        reference()
        return 0
    if not args.run or not args.telemetry:
        parser.error("--run and --telemetry are required")
    return check(args)


if __name__ == "__main__":
    raise SystemExit(main())
