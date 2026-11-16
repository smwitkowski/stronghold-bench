"""Summarize predeclared MVM behaviour from signed logs and replay telemetry."""
import argparse
from collections import Counter, deque
import gzip
import json
from pathlib import Path

import mvm_replay

ATTACKS = {"attack", "attack_ground", "attack_wall", "attack_building", "dig_tunnel",
           "throw_cow", "set_ladder", "fill_moat", "attack_enemy_lord"}
ECONOMY = set("hovel woodcutter iron_mine hunters_post stockpile bakery brewery granary quarry inn market well wheat_farm hops_farm apple_orchard dairy_farm mill chapel church apothecary cathedral ox_tether pitch_rig gallows stocks maypole garden cess_pit burning_stake gibbet dungeon stretching_rack chopping_block dunking_stool statue shrine dancing_bear".split())
MILITARY = set("mercenary_post barracks armory fletcher blacksmith poleturner armourer tanner engineers_guild tunnelers_guild stables oil_smelter".split())
DEFENCE = set("large_gatehouse gatehouse lookout_tower perimeter_tower defense_turret square_tower round_tower drawbridge killing_pit pitch_ditch water_pot dog_cage".split())
FORTIFICATIONS = set("large_gatehouse gatehouse lookout_tower perimeter_tower defense_turret square_tower round_tower".split())
CATEGORIES = {name: category for category, names in (("economy", ECONOMY), ("military", MILITARY), ("defence", DEFENCE)) for name in names}


def at(samples, tick):
    eligible = [value for t, value in samples if t <= tick]
    if not eligible:
        raise ValueError(f"no sample at or before tick {tick}")
    return eligible[-1]


def neighbors(cell):
    u, v = cell
    return ((u - 1, v - 1), (u + 1, v - 1), (u - 1, v + 1), (u + 1, v + 1))


def footprint(building):
    return {(u, v) for v, lo, hi in building[5] for u in range(lo, hi + 1) if u % 2 == v % 2}


def enclosed(rows, buildings, seat):
    # One node per tile, identified by the left cell of its two-cell screen footprint.
    cells = {(u, v): ch for v, row in enumerate(rows) for u, ch in enumerate(row)
             if u % 2 == v % 2 and ch != " "}
    keeps = [b for b in buildings if b[1] == "keep" and b[2] == seat]
    if len(keeps) != 1:
        raise ValueError(f"seat {seat}: expected one keep, found {len(keeps)}")
    keep = footprint(keeps[0])
    if not keep:
        raise ValueError("empty keep footprint")
    blocked = {cell for cell, ch in cells.items() if ch != "."}
    for b in buildings:
        if b[1] in FORTIFICATIONS:
            blocked.update(footprint(b))
    walkable = set(cells) - blocked
    targets = {n for c in keep for n in neighbors(c) if n not in keep and n in walkable}
    border = {c for c, ch in cells.items() if ch == "#" and any(n not in cells for n in neighbors(c))}
    queue = deque(border)
    while queue:
        for n in neighbors(queue.popleft()):
            if cells.get(n) == "#" and n not in border:
                border.add(n)
                queue.append(n)
    sources = {c for c in walkable if any(n not in cells or n in border for n in neighbors(c))}
    if not sources:
        raise ValueError("no walkable enclosure flood sources on the map edge")
    queue = deque(sources)
    seen = set(sources)
    while queue:
        c = queue.popleft()
        if c in targets:
            return False, len(sources)
        for n in neighbors(c):
            if n in walkable and n not in seen:
                seen.add(n)
                queue.append(n)
    return True, len(sources)


def first_damage(tel, target):
    previous = {}
    losses = []
    for tick, units in tel["frames"]:
        current = {(u[0], u[1], u[2]): u[5] for u in units if u[2] == target}
        if any(k in previous and hp < previous[k] for k, hp in current.items()):
            losses.append(tick)
        previous = current
    previous = {}
    for tick, hp_rows in tel["building_hp"]:
        buildings = at(tel["buildings"], tick)
        owned = {b[0] for b in buildings if b[2] == target}
        current = {bid: hp for bid, hp, _ in hp_rows if bid in owned}
        if any(bid in previous and hp < previous[bid] for bid, hp in current.items()):
            losses.append(tick)
        previous = current
    return min(losses, default=None)


def snapshot(tel, seat, tick):
    b = at(tel["buildings"], tick)
    rows = at(tel["terrain_layers"], tick)
    economy = at(tel["economy"], tick)[str(seat)]
    counts = Counter()
    for building in b:
        name = building[1]
        if name != "keep" and name not in CATEGORIES:
            raise ValueError(f"unknown building type {name!r}")
        if building[2] == seat and name != "keep":
            counts[CATEGORIES[name]] += 1
    wall_chars = {str(seat), chr(ord("A") + seat - 1), chr(ord("I") + seat - 1)}
    walls = sum(ch in wall_chars for v, row in enumerate(rows) for u, ch in enumerate(row) if u % 2 == v % 2)
    sample_ticks = {name: max(t for t, _ in tel[name] if t <= tick)
                    for name in ("buildings", "terrain_layers", "economy")}
    is_enclosed, sources = enclosed(rows, b, seat)
    return {"sample_ticks": sample_ticks, "population": economy["population"], "gold": economy["gold"],
            "buildings": {k: counts[k] for k in ("economy", "military", "defence")},
            "wall_tiles": walls, "enclosed": is_enclosed, "sources": sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--telemetry", required=True)
    parser.add_argument("--dir", default="logs/mvm-league")
    parser.add_argument("--at", type=int, action="append", help="sample tick (repeatable; default 4800)")
    parser.add_argument("--expect-enclosed", action="append", default=[])
    parser.add_argument("--expect-open", action="append", default=[])
    args = parser.parse_args()
    if args.at and any(tick < 0 for tick in args.at):
        parser.error("sample ticks must be non-negative")
    sample_points = list(dict.fromkeys(args.at or [4800]))
    directory = Path(args.dir) / args.run
    key = (directory / "log.key").read_text().strip().encode()
    results = [json.loads(line) for line in (directory / "results.jsonl").read_text().splitlines() if line.strip()]
    checks, seen = [], set()
    for result in results:
        if "error" in result:
            continue
        match = result["match_id"]
        entries = [json.loads(line) for line in (directory / "logs" / (match + ".jsonl")).read_text().splitlines() if line.strip()]
        mvm_replay.verify(entries, key)
        completed = mvm_replay.slices(entries)
        starts, elapsed = {}, 0
        for slice_entry in completed:
            starts[slice_entry["slice"]] = elapsed
            elapsed += slice_entry["ticks_run"]
        with gzip.open(Path(args.telemetry) / (match + ".telemetry.json.gz"), "rt") as f:
            tel = json.load(f)
        end = tel["economy"][-1][0]
        for seat in (1, 2):
            policy = result[f"p{seat}"]
            samples = {f"at_{tick}": snapshot(tel, seat, tick) for tick in sample_points}
            final = snapshot(tel, seat, end)
            attack = next((starts[e["slice"]] for e in entries if e.get("kind") == "command" and e.get("player") == seat
                           and e.get("cmd") in ATTACKS and e.get("result", {}).get("ok") is True), None)
            damage = first_damage(tel, 3 - seat)
            print(json.dumps({"match": match, "seat": seat, "policy": policy, **samples, "end": final,
                              "first_accepted_attack_tick": attack, "first_opponent_observed_hp_loss_tick": damage}, sort_keys=True))
            for expected, policies in ((True, args.expect_enclosed), (False, args.expect_open)):
                if policy in policies:
                    seen.add(policy)
                    checks.append(final["enclosed"] == expected)
    if args.expect_enclosed or args.expect_open:
        passed = all(checks) and set(args.expect_enclosed + args.expect_open) <= seen
        print("ENCLOSURE-CHECK " + ("PASS" if passed else "FAIL"))
        return 0 if passed else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
