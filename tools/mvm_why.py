"""Build a reproducible, offline explanation from signed MVM league records."""
import argparse
import gzip
import html
import json
from pathlib import Path
import statistics
import subprocess
import sys

import mvm_behaviour as behaviour
import mvm_h2h_analysis as h2h
import mvm_replay
import mvm_report

RUNS = {"v4": "cdx-h2h", "peace": "cdx-peace"}
HERE = Path(__file__).resolve().parent


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def seat_for(row, model):
    for seat in (1, 2):
        if model in row[f"p{seat}"].lower():
            return seat
    raise ValueError(f"{row['match_id']}: no {model} seat")


def collect(args):
    data = {"numbers": {}, "quotes": [], "matches": {}, "picks": {}, "games": {}, "lost": {}}
    for label, run in RUNS.items():
        directory = Path(args.league_root) / run
        rows = sorted(read_jsonl(directory / "results.jsonl"), key=lambda row: row["match_id"])
        key = (directory / "log.key").read_text().strip().encode()
        traces = read_jsonl(directory / "trace.jsonl")
        lost = h2h.lost_turns(rows, (Path(args.cdx_root) / f"{run}.log").read_text(), directory / "logs", key)
        data["lost"][label] = sum(x["lost"] for x in lost)
        games = []
        for row in rows:
            match = row["match_id"]
            entries = read_jsonl(directory / "logs" / f"{match}.jsonl")
            mvm_replay.verify(entries, key)
            with gzip.open(Path(args.telemetry_root) / run / f"{match}.telemetry.json.gz", "rt") as f:
                tel = json.load(f)
            facts = mvm_report.facts(tel, entries)
            players = {name: seat_for(row, name) for name in ("sol", "luna")}
            notes = [dict(match=match, player=t["player"], turn=t["turn"], text=t.get("note", ""),
                          model=t["model"], tick=t["saw"]["state"].get("tick", 0))
                     for t in traces if t.get("match_id") == match and t.get("note")]
            data["quotes"].extend(notes)
            snapshots = {name: {"early": behaviour.snapshot(tel, seat, 4800),
                                "end": behaviour.snapshot(tel, seat, tel["economy"][-1][0])}
                         for name, seat in players.items()}
            measures = {}
            for name, seat in players.items():
                commands = [e for e in entries if e.get("kind") == "command" and e.get("player") == seat
                            and e.get("result", {}).get("ok") is True]
                recruit = [e for e in commands if e["cmd"] == "recruit"]
                trade = [e for e in commands if e["cmd"] == "trade"]
                mix = {}
                for e in recruit:
                    unit = e["args"]["unit"]
                    mix[unit] = mix.get(unit, 0) + e["args"].get("count", 1)
                lord_ids = {u[0] for _, units in tel["frames"] for u in units if u[1] == "lord" and u[2] == seat}
                lord_samples = [(tick, u) for tick, units in tel["frames"] for u in units if u[1] == "lord" and u[2] == seat]
                hit = facts["seats"][seat]["lord_first_hit"]
                keep = facts["keeps"][seat]
                def distance(unit):
                    return ((2 * (unit[3] - keep[0])) ** 2 + (unit[4] - keep[1]) ** 2) ** .5
                hit_lord = next((u for t, u in lord_samples if t == hit), None)
                measures[name] = {"recruit_gold": -sum(e["result"]["result"]["gold"] for e in recruit),
                                  "trade_gold": sum(e["result"]["result"]["gold"] for e in trade),
                                  "bought": any(e["result"]["result"]["gold"] < 0 for e in trade),
                                  "recruits": mix,
                                  "lord_moves": sum(bool(lord_ids.intersection(e["args"].get("unit_ids", []))) for e in commands if e["cmd"] == "move"),
                                  "lord_moves_before_hit": sum(bool(lord_ids.intersection(e["args"].get("unit_ids", []))) and (hit is None or e['tick'] < hit) for e in commands if e["cmd"] == "move"),
                                  "lord_moves_after_hit": sum(bool(lord_ids.intersection(e["args"].get("unit_ids", []))) and hit is not None and e['tick'] >= hit for e in commands if e["cmd"] == "move"),
                                  "hit_distance": distance(hit_lord) if hit_lord else None,
                                  "last_lord_distance": distance(lord_samples[-1][1]) if lord_samples else None,
                                  "fortification_orders": sum((e['cmd'] == 'build_wall' and e['args'].get('kind', 'wall') in ('wall', 'low_wall')) or (e['cmd'] == 'build' and e['args'].get('building') in behaviour.FORTIFICATIONS) for e in commands),
                                  "wall_order_tiles": sum(e['result']['result']['tiles'] for e in commands if e['cmd'] == 'build_wall' and e['args'].get('kind', 'wall') in ('wall', 'low_wall')),
                                  "build_orders": {kind: sum((e["cmd"] == "build_wall" and e["args"].get("kind", "wall") in ("wall", "low_wall")) if kind == "wall" else (e["cmd"] == "build" and e["args"].get("building") == kind) for e in commands)
                                                   for kind in ("wall", "gatehouse", "large_gatehouse")}}
            states = [t for t in traces if t.get("match_id") == match]
            game = dict(row=row, tel=tel, facts=facts, players=players, notes=notes, snapshots=snapshots, entries=entries, measures=measures, states=states)
            games.append(game)
            data["matches"][match] = row["ticks"]
        data["games"][label] = games
        if label == "v4":
            wins = [g for g in games if g["row"]["winner"] == g["players"]["sol"]]
            wins.sort(key=lambda g: (g["row"]["ticks"], g["row"]["match_id"]))
            selected = wins[len(wins) // 2] if wins else None
        else:
            attacks_by_model = {name: [g["facts"]["seats"][g["players"][name]]["first_attack_order"]
                        for g in games if g["facts"]["seats"][g["players"][name]]["first_attack_order"] is not None]
                       for name in ("sol", "luna")}
            medians = {name: statistics.median(values) for name, values in attacks_by_model.items() if values}
            def distance(g):
                attacks = [g["facts"]["seats"][g["players"][name]]["first_attack_order"] for name in ("sol", "luna")]
                return (sum(abs(t - medians[n]) if t is not None and n in medians else float("inf") for n, t in zip(("sol", "luna"), attacks)), g["row"]["match_id"])
            eligible = [g for g in games if all(g["facts"]["seats"][g["players"][name]]["first_attack_order"] is not None for name in ("sol", "luna"))]
            selected = min(eligible, key=distance) if eligible and len(medians) == 2 else None
        data["picks"][label] = selected["row"]["match_id"] if selected else None
    data["numbers"] = aggregate(data)
    supplemental, data["status"] = extra_measures(data)
    data["numbers"].update(supplemental)
    data["numbers"].update(turn_numbers(data))
    data["all_numbers"] = dict(data["numbers"])
    parser = _WhyParser()
    parser.feed(render(data))
    displayed = {n.attrs['data-n'] for n in _why_walk(parser.root) if 'data-n' in n.attrs}
    data["numbers"] = {key: value for key, value in data["numbers"].items() if key in displayed}
    return data


def note_excerpt(text):
    if len(text) <= 200:
        return text.strip()
    head = text[:200]
    if not text[200].isspace():
        head = head.rsplit(' ', 1)[0] if ' ' in head else ''
    return head.strip()


def timeline_notes(game):
    moments = []
    for model in ("sol", "luna"):
        seat = game["players"][model]
        stats = game["facts"]["seats"][seat]
        for field, label in (("first_attack_order", "first attack order"), ("arrived_at_enemy_keep", "arrival at enemy keep"), ("lord_first_hit", "lord first hit")):
            if stats[field] is not None:
                moments.append((seat, stats[field], f"{model.title()} {label}"))
        moments.append((seat, game["row"]["ticks"], f"{model.title()} end"))
    chosen = []
    for seat, tick, label in moments:
        eligible = [n for n in game["notes"] if n["player"] == seat and n["tick"] <= tick]
        if eligible:
            note = max(eligible, key=lambda n: (n["tick"], n["turn"]))
            existing = next ( (n for n in chosen if (n["player"], n["turn"]) == (note["player"], note["turn"])), None)
            if existing:
                existing['moment_labels'].append(label)
                existing['moment_ticks'].append(tick)
            else:
                chosen.append({**note, 'moment_labels': [label], 'moment_ticks': [tick]})
    return chosen


def aggregate(data):
    """Compute source-backed measures without relying on serialized page data."""
    numbers = {"limit.prompt_tokens": 25000, "limit.game_ticks": 14400, "limit.radius": 30, "measure.early_tick": 4800, "measure.gold_threshold": 200, "measure.keep_walls": 25, "measure.gold_high": 1200, "measure.gold_low": 150, "measure.zero": 0, "measure.first_seat": 1, "limit.peace_pairs": 3}
    numbers['limit.near_empty_units'] = 1
    near_empty_counts = [sum(len(units) == 1 for _, units in g['tel']['frames']) for games in data['games'].values() for g in games]
    numbers['limit.near_empty_files'] = sum(count > 0 for count in near_empty_counts)
    numbers['limit.near_empty_frames'] = sum(near_empty_counts)
    data['near_empty_one_each'] = all(count == 1 for count in near_empty_counts if count > 0)
    for run, games in data["games"].items():
        numbers[f"{run}.games"] = len(games)
        numbers[f"{run}.draws"] = sum(g["row"]["winner"] is None for g in games)
        numbers[f"{run}.lost_turns"] = data["lost"][run]
        numbers[f"{run}.sol_wins"] = sum(g["row"]["winner"] == g["players"]["sol"] for g in games)
        numbers[f"{run}.sol_losses"] = sum(g["row"]["winner"] == g["players"]["luna"] for g in games)
        numbers[f"{run}.sol_larger_army"] = sum(g["facts"]["seats"][g["players"]["sol"]]["army_peak"] > g["facts"]["seats"][g["players"]["luna"]]["army_peak"] for g in games)
        for seat in (1, 2):
            numbers[f"{run}.sol_seat.{seat}.decisive_wins"] = sum(g['row']['winner'] == seat and g['players']['sol'] == seat for g in games)
            numbers[f"{run}.sol_seat.{seat}.decisive_games"] = sum(g['row']['winner'] is not None and g['players']['sol'] == seat for g in games)
        numbers[f"{run}.seeds.min"] = min(g["row"]["seed"] for g in games)
        numbers[f"{run}.seeds.max"] = max(g["row"]["seed"] for g in games)
        attack_pairs = [(g["facts"]["seats"][g["players"]["sol"]]["first_attack_order"], g["facts"]["seats"][g["players"]["luna"]]["first_attack_order"]) for g in games]
        numbers[f"{run}.luna_attacks_first"] = sum(a is not None and b is not None and b < a for a, b in attack_pairs)
        numbers[f"{run}.attacks_same_tick"] = sum(a is not None and b is not None and a == b for a, b in attack_pairs)
        if run == 'v4':
            ranked = sorted((g for g in games if g['snapshots']['luna']['early'] is not None), key=lambda g: (-g['snapshots']['luna']['early']['population'], g['row']['match_id']))
            draw_count = sum(g['row']['winner'] is None for g in games)
            cutoff = ranked[min(draw_count, len(ranked)) - 1]['snapshots']['luna']['early']['population'] if draw_count and ranked else None
            numbers['v4.draw_population_cutoff_rank'] = draw_count
            numbers['v4.draw_population_cutoff'] = cutoff if cutoff is not None else 'not observed'
            data['draw_population_cutoff_matches'] = [g['row']['match_id'] for g in ranked if cutoff is not None and g['snapshots']['luna']['early']['population'] == cutoff]
            numbers['v4.draws_among_largest_luna_populations'] = sum(g['row']['winner'] is None and cutoff is not None and g['snapshots']['luna']['early']['population'] >= cutoff for g in ranked)
            draws = [g for g in ranked if g['row']['winner'] is None]
            for i, g in enumerate(draws):
                numbers[f'v4.draw_luna_population.{i}'] = g['snapshots']['luna']['early']['population']
        arrivals = [(g["facts"]["seats"][g["players"][name]]["arrived_at_enemy_keep"], g["row"]["match_id"], g["row"]["ticks"]) for g in games for name in ("sol", "luna")]
        arrivals = [(a, match, end) for a, match, end in arrivals if a is not None]
        if arrivals:
            first = min(arrivals)
            numbers[f"{run}.earliest_arrival"] = first[0]
            numbers[f"{run}.ticks_after_earliest_arrival"] = first[2] - first[0]
        else:
            numbers[f"{run}.earliest_arrival"] = "not observed"
            numbers[f"{run}.ticks_after_earliest_arrival"] = "not observed"
        if run == "v4":
            won = [g for g in games if g["row"]["winner"] == g["players"]["sol"]]
            for label, has in (("horse_archer", True), ("no_horse_archer", False)):
                durations = [g["row"]["ticks"] for g in won if bool(g["measures"]["sol"]["recruits"].get("horse_archer", 0)) == has]
                numbers[f"{run}.wins.{label}.count"] = len(durations)
                numbers[f"{run}.wins.{label}.min"] = min(durations) if durations else "not observed"
                numbers[f"{run}.wins.{label}.max"] = max(durations) if durations else "not observed"
            kill_times = [g["row"]["ticks"] - g["facts"]["seats"][g["players"]["sol"]]["arrived_at_enemy_keep"] for g in won if g["facts"]["seats"][g["players"]["sol"]]["arrived_at_enemy_keep"] is not None]
            numbers[f"{run}.arrival_to_kill.n"] = len(kill_times)
            numbers[f"{run}.arrival_to_kill.median"] = statistics.median(kill_times) if kill_times else "not observed"
        typical = next((g for g in games if g["row"]["match_id"] == data["picks"][run]), None)
        if typical:
            numbers[f"{run}.timeline.end"] = typical["row"]["ticks"]
            series = typical['facts']['series']
            econ = typical['tel']['economy']
            numbers[f'{run}.timeline.scale.population'] = max(row[str(seat)]['population'] for _, row in econ for seat in (1, 2))
            numbers[f'{run}.timeline.scale.gold'] = max(row[str(seat)]['gold'] for _, row in econ for seat in (1, 2))
            numbers[f'{run}.timeline.scale.army'] = max(v for seat in (1, 2) for v in series['soldiers'][seat])
            numbers[f'{run}.timeline.scale.lord'] = max(v for seat in (1, 2) for v in series['lord'][seat])
            for i, note in enumerate(timeline_notes(typical)):
                numbers[f"{run}.timeline.quote.{i}.turn"] = note["turn"]
                numbers[f"{run}.timeline.quote.{i}.tick"] = note["tick"]
                for j, tick in enumerate(note['moment_ticks']):
                    numbers[f"{run}.timeline.quote.{i}.moment.{j}"] = tick
            for model in ("sol", "luna"):
                seat = typical["players"][model]
                f = typical["facts"]["seats"][seat]
                snap = typical["snapshots"][model]["early"]
                for key, value in {"population": snap["population"] if snap else None, "gold": snap["gold"] if snap else None, "army": f["soldiers_end"],
                                   "attack": f["first_attack_order"], "hit": f["lord_first_hit"], "hp": f["lord_health_end"],
                                   "arrival": f["arrived_at_enemy_keep"], "peak": f["army_peak"], "peak_tick": f["army_peak_tick"]}.items():
                    numbers[f"{run}.timeline.{model}.{key}"] = value if value is not None else "not observed"
        for model in ("sol", "luna"):
            def stat(g):
                return g["facts"]["seats"][g["players"][model]]
            def measure(g):
                return g["measures"][model]
            def early(g):
                return g["snapshots"][model]["early"]
            def final(g):
                return g["snapshots"][model]["end"]
            values = {
                "recruit_gold": [measure(g)["recruit_gold"] for g in games],
                "trade_gold": [measure(g)["trade_gold"] for g in games],
                "gold_early": [early(g)["gold"] for g in games if early(g) is not None],
                "army_peak": [stat(g)["army_peak"] for g in games],
                "lord_moves": [measure(g)["lord_moves"] for g in games],
                "economy_buildings": [early(g)["buildings"]["economy"] for g in games if early(g) is not None],
                "defence_buildings": [final(g)["buildings"]["defence"] for g in games],
                "wall_tiles": [max(0, final(g)["wall_tiles"] - 25) for g in games],
                "arrival": [stat(g)["arrived_at_enemy_keep"] for g in games if stat(g)["arrived_at_enemy_keep"] is not None],
                "first_attack": [stat(g)["first_attack_order"] for g in games if stat(g)["first_attack_order"] is not None],
                "first_hit": [stat(g)["lord_first_hit"] for g in games if stat(g)["lord_first_hit"] is not None],
            }
            for key, valueset in values.items():
                numbers[f"{run}.{model}.{key}.n"] = len(valueset)
                if valueset:
                    numbers[f"{run}.{model}.{key}.median"] = statistics.median(valueset)
                    numbers[f"{run}.{model}.{key}.min"] = min(valueset)
                    numbers[f"{run}.{model}.{key}.max"] = max(valueset)
                else:
                    for statistic in ("median", "min", "max"):
                        numbers[f"{run}.{model}.{key}.{statistic}"] = "not observed"
            prefix = f"{run}.{model}."
            numbers[prefix + "early_samples"] = sum(early(g) is not None for g in games)
            numbers[prefix + "arrivals"] = len(values["arrival"])
            numbers[prefix + "hit_games"] = len(values["first_hit"])
            numbers[prefix + "bought_games"] = sum(measure(g)["bought"] for g in games)
            numbers[prefix + "gold_at_most_200"] = sum(early(g)["gold"] <= 200 for g in games if early(g) is not None)
            numbers[prefix + "enclosed_early"] = sum(early(g)["enclosed"] for g in games if early(g) is not None)
            numbers[prefix + "enclosed_end"] = sum(final(g)["enclosed"] for g in games)
            numbers[prefix + "lord_moves_total"] = sum(measure(g)["lord_moves"] for g in games)
            numbers[prefix + "lord_moves_before_hit"] = sum(measure(g)["lord_moves_before_hit"] for g in games)
            numbers[prefix + "lord_moves_after_hit"] = sum(measure(g)["lord_moves_after_hit"] for g in games)
            numbers[prefix + "first_hit_within_30"] = sum(measure(g)["hit_distance"] is not None and measure(g)["hit_distance"] <= 30 for g in games)
            numbers[prefix + "dead_last_beyond_30"] = sum(stat(g)["lord_health_end"] == 0 and measure(g)["last_lord_distance"] is not None and measure(g)["last_lord_distance"] > 30 for g in games)
            numbers[prefix + "gold_at_most_150"] = sum(early(g)["gold"] <= 150 for g in games if early(g) is not None)
            numbers[prefix + "gold_at_least_1200"] = sum(early(g)["gold"] >= 1200 for g in games if early(g) is not None)
            numbers[prefix + "no_added_walls"] = sum(final(g)["wall_tiles"] <= 25 for g in games)
            numbers[prefix + "lowest_lord_health_end"] = min(stat(g)["lord_health_end"] for g in games)
            numbers[prefix + "lord_deaths"] = sum(stat(g)["lord_health_end"] == 0 for g in games)
            no_walls = [final(g)["gold"] for g in games if final(g)["wall_tiles"] <= 25]
            numbers[prefix + "no_wall_most_gold"] = max(no_walls) if no_walls else "not observed"
            deaths = sum(stat(g)["soldiers_lost"] for g in games)
            numbers[prefix + "losses.total"] = deaths
            numbers[prefix + "field_loss_percent"] = round(100 * sum(stat(g)["lost_at"]["field"] for g in games) / deaths, 1) if deaths else "not observed"
            for place in ("home", "field", "enemy keep"):
                numbers[prefix + "losses." + place] = sum(stat(g)["lost_at"][place] for g in games)
            units = {}
            for g in games:
                for unit, count in measure(g)["recruits"].items():
                    units[unit] = units.get(unit, 0) + count
            numbers[prefix + "recruits.total"] = sum(units.values())
            numbers[prefix + "recruits.per_game"] = round(sum(units.values()) / len(games), 1) if games else "not observed"
            numbers[prefix + "recruit_gold_per_unit"] = round(sum(measure(g)["recruit_gold"] for g in games) / sum(units.values()), 2) if sum(units.values()) else "not observed"
            for group, members in {"mercenaries": ("assassin", "horse_archer"),
                                   "trained": ("slave", "archer", "arabian_archer"),
                                   "ranged": ("slinger", "archer")}.items():
                count = sum(units.get(unit, 0) for unit in members)
                numbers[prefix + "recruits." + group] = count
                numbers[prefix + "recruits." + group + ".percent"] = round(100 * count / sum(units.values()), 1) if units else "not observed"
            for kind in ("wall", "gatehouse", "large_gatehouse"):
                numbers[prefix + "build_orders." + kind] = sum(measure(g)["build_orders"][kind] for g in games)
            accepted_build_wall = sum(o["ok"] for g in games for o in g["facts"]["orders"][g["players"][model]] if o["cmd"] == "build_wall")
            numbers[prefix + "order_mix.build_wall.mean"] = accepted_build_wall / len(games) if games else 0
    without_walls = [(g['snapshots'][model]['end']['gold'], model) for g in data['games']['peace'] for model in ('sol', 'luna') if g['snapshots'][model]['end']['wall_tiles'] <= 25]
    if without_walls:
        numbers['peace.no_wall_most_gold'] = max(without_walls)[0]
        data['no_wall_most_gold_models'] = sorted({model for gold, model in without_walls if gold == numbers['peace.no_wall_most_gold']})
    else:
        numbers['peace.no_wall_most_gold'] = 'not observed'
        data['no_wall_most_gold_models'] = []
    for run in RUNS:
        for ident in ('1', '2', '3', '4'):
            for i, (_, tick) in enumerate(sorted(required_links(data, run, ident))):
                numbers[f'{run}.reason.{ident}.moment.{i}'] = tick
    return numbers



"""Supplemental predeclared why-page measures and conservative assessments."""
from collections import Counter
from statistics import median


def ordered_ring(game, model):
    """Return whether accepted native-coordinate walls enclose the observed own keep."""
    from collections import deque
    seat = game['players'][model]
    commands = [e for e in game['entries'] if e.get('kind') == 'command' and e.get('player') == seat and e.get('result', {}).get('ok') is True]
    walls = set()
    gates = False
    for e in commands:
        args = e.get('args', {})
        if e.get('cmd') == 'build' and args.get('building') in ('gatehouse', 'gatehouse_turned', 'large_gatehouse', 'large_gatehouse_turned'):
            gates = True
        if e.get('cmd') != 'build_wall' or args.get('kind', 'wall') not in ('wall', 'low_wall'):
            continue
        coords = [args.get(k) for k in ('x1', 'y1', 'x2', 'y2')]
        if not all(type(n) is int for n in coords):
            return None
        x, y, x2, y2 = coords
        if x != x2 and y != y2:
            return None
        walls.update((xx, yy) for xx in range(min(x, x2), max(x, x2) + 1) for yy in range(min(y, y2), max(y, y2) + 1))
    if not walls:
        return None if gates else False
    xmin, xmax = min(x for x, y in walls) - 1, max(x for x, y in walls) + 1
    ymin, ymax = min(y for x, y in walls) - 1, max(y for x, y in walls) + 1
    if (xmax - xmin + 1) * (ymax - ymin + 1) > 1000000:
        return None
    exterior = {(xmin, ymin)}
    queue = deque(exterior)
    while queue:
        x, y = queue.popleft()
        for point in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
            px, py = point
            if xmin <= px <= xmax and ymin <= py <= ymax and point not in walls and point not in exterior:
                exterior.add(point)
                queue.append(point)
    inside = {(x, y) for x in range(xmin, xmax + 1) for y in range(ymin, ymax + 1)} - exterior - walls
    if not inside:
        return None if gates else False
    keep = None
    for trace in game.get('states', []):
        if trace.get('player') != seat:
            continue
        state = trace.get('saw', {}).get('state', {})
        keeps = state.get('my_buildings', {}).get('keep', [])
        if keeps and len(keeps[0]) >= 3:
            keep = keeps[0]
            break
    if not keep:
        raise ValueError(f"{game['row']['match_id']}: seat {seat}: missing trace saw.state.my_buildings.keep")
    center = (keep[1], keep[2])
    if center in inside:
        return True
    if center in walls:
        return None
    return None if gates else False


def wall_tiles_not_stockpile(tel, seat, tick):
    """Count own wall-class cells outside own stockpile footprint and proximity proxy."""
    rows = behaviour.at(tel["terrain_layers"], tick)
    buildings = behaviour.at(tel["buildings"], tick)
    stockpiles = [b for b in buildings if b[1] == "stockpile" and b[2] == seat]
    footprints = set().union(*(behaviour.footprint(b) for b in stockpiles))
    wall_chars = {str(seat), chr(ord("A") + seat - 1), chr(ord("I") + seat - 1)}
    return sum(ch in wall_chars and (u, v) not in footprints
               and not any(abs(u - b[3]) + 2 * abs(v - b[4]) <= 8 for b in stockpiles)
               for v, row in enumerate(rows) for u, ch in enumerate(row) if u % 2 == v % 2)


def extra_measures(data):
    """Return (extra numeric measures, reason statuses); unknown stays explicitly unassessed."""
    numbers = {}
    status = {(run, str(i)): "Not fully assessed" for run in ("v4", "peace") for i in range(1, 5)}
    v4, peace = data["games"]["v4"], data["games"]["peace"]
    def fact(g, model):
        return g["facts"]["seats"][g["players"][model]]
    def mix(games, model):
        result = Counter()
        for g in games:
            result.update(g["measures"][model]["recruits"])
        return result
    if v4:
        gold_matches = sum(g["measures"]["luna"]["recruit_gold"] > 0 and g["measures"]["luna"]["recruit_gold"] >= g["measures"]["sol"]["recruit_gold"] for g in v4)
        army_matches = sum(fact(g, "luna")["army_peak"] >= fact(g, "sol")["army_peak"] for g in v4)
        numbers['v4.luna_matching_recruit_gold'] = gold_matches
        numbers['v4.luna_matching_army'] = army_matches
        sol_total = sum(fact(g, "sol")["soldiers_lost"] for g in v4)
        sol_enemy = sum(fact(g, "sol")["lost_at"]["enemy keep"] for g in v4)
        numbers['v4.sol.enemy_loss_half_margin'] = sol_enemy - sol_total / 2 if sol_total else 'not observed'
        numbers['v4.sol.enemy_loss_half_threshold'] = sol_total / 2 if sol_total else 'not observed'
        if max(gold_matches, army_matches) > len(v4) / 2:
            status[("v4", "1")] = "Falsified: Luna matched Sol in most games"
        else:
            status[("v4", "1")] = "Not falsified by the declared matching test"
        sol_arrivals = sum(fact(g, "sol")["arrived_at_enemy_keep"] is not None for g in v4)
        luna_arrivals = sum(fact(g, "luna")["arrived_at_enemy_keep"] is not None for g in v4)
        home = {model: sum(fact(g, model)["lost_at"]["home"] for g in v4) for model in ("sol", "luna")}
        losses = {model: sum(fact(g, model)["soldiers_lost"] for g in v4) for model in ("sol", "luna")}
        for model in ("sol", "luna"):
            numbers[f"v4.{model}.home_loss_percent"] = round(100 * home[model] / losses[model], 1) if losses[model] else "not observed"
            numbers[f"v4.{model}.arrival_percent"] = round(100 * sum(fact(g, model)["arrived_at_enemy_keep"] is not None for g in v4) / len(v4), 1)
        if luna_arrivals >= sol_arrivals or (all(losses.values()) and home["sol"] / losses["sol"] >= home["luna"] / losses["luna"]):
            status[("v4", "2")] = "Falsified: home-loss shares or arrival shares do not support the claim"
        else:
            status[("v4", "2")] = "Not falsified by observed home-loss and arrival shares"
        deaths = [g["measures"]["luna"]["last_lord_distance"] for g in v4 if fact(g, "luna")["lord_health_end"] == 0 and g["measures"]["luna"]["last_lord_distance"] is not None]
        if deaths and sum(d <= 30 for d in deaths) > len(deaths) / 2:
            status[("v4", "3")] = "Falsified: the lord mostly died at the keep; the keep was undefended"
        elif deaths:
            status[("v4", "3")] = "Not falsified by observed last lord positions"
        a, b = mix(v4, "sol"), mix(v4, "luna")
        numbers["v4.recruit_mix_overlap_percent"] = "not observed"
        if sum(a.values()) and sum(b.values()):
            overlap = sum(min(a[u] / sum(a.values()), b[u] / sum(b.values())) for u in sorted(a.keys() | b.keys()))
            numbers["v4.recruit_mix_overlap_percent"] = round(100 * overlap, 1)
            if overlap > .5:
                status[("v4", "4")] = "Falsified: recruit mixes overlapped by more than half"
            else:
                status[("v4", "4")] = "Not falsified by recruit mix overlap"
    if v4 and peace:
        unchanged = []
        for model in ("sol", "luna"):
            for key in ("recruit_gold", "trade_gold"):
                before = median(g["measures"][model][key] for g in v4)
                after = median(g["measures"][model][key] for g in peace)
                if before == after:
                    unchanged.append(f"{model.title()} {key.replace('_', ' ')}")
        if unchanged:
            status[("peace", "1")] = "Falsified: unchanged median " + ", ".join(unchanged)
        else:
            status[("peace", "1")] = "Not falsified by median gold comparisons"
        # Mounted archers are ranged, not melee; units classified here are the
        # mercenary post melee types used by the game.
        melee = {"slave", "assassin", "arabian_swordsman"}
        complete_peace_armies = True
        for model in ("sol", "luna"):
            recruits = mix(peace, model)
            total = sum(recruits.values())
            numbers[f'peace.{model}.melee_recruits'] = sum(recruits[u] for u in melee)
            deaths = sum(fact(g, model)["soldiers_lost"] for g in peace)
            enemy = sum(fact(g, model)["lost_at"]["enemy keep"] for g in peace)
            complete_peace_armies &= bool(total and deaths)
            if total and sum(recruits[u] for u in melee) > total / 2:
                status[("peace", "2")] = "Falsified: a peace army was mostly mercenary melee"
            if deaths and enemy > deaths / 2:
                status[("peace", "2")] = "Falsified: most losses were at the enemy keep"
        if status[("peace", "2")] == "Not fully assessed":
            status[("peace", "2")] = "Not falsified by observed recruit mix and loss locations"
        v4_median = data["numbers"].get("v4.arrival_to_kill.median")
        remaining = [g["row"]["ticks"] - arrival for g in peace for model in ("sol", "luna")
                     if (arrival := fact(g, model)["arrived_at_enemy_keep"]) is not None]
        numbers['peace.ticks_after_arrival.min'] = min(remaining) if remaining else 'not observed'
        numbers['peace.ticks_after_arrival.max'] = max(remaining) if remaining else 'not observed'
        numbers['peace.arrival_min_margin'] = min(remaining) - v4_median if remaining and isinstance(v4_median, (int, float)) else 'not observed'
        numbers['peace.arrival_max_margin'] = max(remaining) - v4_median if remaining and isinstance(v4_median, (int, float)) else 'not observed'
        if remaining and isinstance(v4_median, (int, float)):
            if all(t < v4_median for t in remaining):
                status[("peace", "3")] = "Falsified: every arrival left less time than the v4 median"
            else:
                status[("peace", "3")] = "Not falsified by arrival time remaining"
        rings = [(g, model, ordered_ring(g, model)) for g in peace for model in ('sol', 'luna')]
        data['peace_rings'] = {(g['row']['match_id'], model): ring for g, model, ring in rings}
        numbers['peace.rings.assessed'] = sum(ring is not None for _, _, ring in rings)
        numbers['peace.rings.ordered'] = sum(ring is True for _, _, ring in rings)
        numbers['peace.rings.total'] = len(rings)
        for g, model, ring in rings:
            prefix = f"peace.seat.{g['row']['match_id']}.{model}"
            numbers[prefix + '.wall_orders'] = g['measures'][model]['build_orders']['wall']
            numbers[prefix + '.wall_order_tiles'] = g['measures'][model]['wall_order_tiles']
            numbers[prefix + '.wall_tiles'] = max(0, g['snapshots'][model]['end']['wall_tiles'] - 25)
            numbers[prefix + '.wall_tiles_not_stockpile'] = wall_tiles_not_stockpile(g['tel'], g['players'][model], g['tel']['economy'][-1][0])
            numbers[prefix + '.wall_tiles_not_stockpile_above_initial'] = max(0, numbers[prefix + '.wall_tiles_not_stockpile'] - wall_tiles_not_stockpile(g['tel'], g['players'][model], g['tel']['economy'][0][0]))
        if any(ring is None for _, _, ring in rings):
            status[("peace", "4")] = "Not fully assessed: gate or keep geometry is unavailable"
        elif any(ring is True and not g['snapshots'][model]['end']['enclosed'] for g, model, ring in rings):
            status[("peace", "4")] = "Falsified: an ordered ring surrounds the keep but the enclosure measure missed it"
        elif any(ring is True for _, _, ring in rings):
            status[("peace", "4")] = "Falsified: an ordered ring surrounds a keep"
        else:
            status[("peace", "4")] = "Not falsified: no accepted wall ring surrounds a keep"
    return numbers, status


def report(args):
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for run in RUNS.values():
        directory = Path(args.league_root) / run
        key = (directory / "log.key").read_text().strip().encode()
        for row in sorted(read_jsonl(directory / "results.jsonl"), key=lambda r: r["match_id"]):
            match = row["match_id"]
            log = directory / "logs" / f"{match}.jsonl"
            mvm_replay.verify(read_jsonl(log), key)
            subprocess.run([sys.executable, str(HERE / "mvm_report.py"), "match", "--telemetry",
                            str(Path(args.telemetry_root) / run / f"{match}.telemetry.json.gz"),
                            "--log", str(log), "--trace", str(directory / "trace.jsonl"), "--out", str(out / f"{match}.html")], check=True)


"""Independent structural and source-data checks for the generated why page."""
from html.parser import HTMLParser
import json
import re
from pathlib import Path
from urllib.parse import urlsplit


class _WhyNode:
    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def text(self):
        return ''.join(c if isinstance(c, str) else c.text() for c in self.children)


class _WhyParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _WhyNode()
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _WhyNode(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(_WhyNode(tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, text):
        self.stack[-1].children.append(text)


def _why_walk(node):
    yield node
    for child in node.children:
        if isinstance(child, _WhyNode):
            yield from _why_walk(child)


def required_links(data, run, reason):
    games = data['games'][run]
    result = set()
    if run == 'v4' and reason == '4':
        wins = sorted((g for g in games if g['row']['winner'] == g['players']['sol']), key=lambda g: (g['row']['ticks'], g['row']['match_id']))
        if not wins:
            return set()
        def mercenary_share(game):
            units = game['measures']['sol']['recruits']
            total = sum(units.values())
            return (sum(units.get(unit, 0) for unit in ('assassin', 'horse_archer')) / total if total else 0, game['row']['match_id'])
        return {(g['row']['match_id'], g['row']['ticks']) for g in (wins[0], wins[-1], min(wins, key=mercenary_share))}
    if run == 'peace' and reason == '3':
        arrivals = [(g['facts']['seats'][g['players'][model]]['arrived_at_enemy_keep'], g['row']['match_id'])
                    for g in games for model in ('sol', 'luna') if g['facts']['seats'][g['players'][model]]['arrived_at_enemy_keep'] is not None]
        if not arrivals:
            return set()
        return {(g['row']['match_id'], min(a for a, match in arrivals if match == g['row']['match_id']))
                for g in games if any(match == g['row']['match_id'] for _, match in arrivals)}
    for g in games:
        match = g['row']['match_id']
        sol = g['facts']['seats'][g['players']['sol']]
        luna = g['facts']['seats'][g['players']['luna']]
        ticks = []
        if run == 'v4':
            if reason == '1': ticks = [sol['army_peak_tick']]
            elif reason == '2': ticks = [sol['arrived_at_enemy_keep']]
            elif reason == '3': ticks = [luna['lord_first_hit'], g['row']['ticks']]
        else:
            if reason == '1': ticks = [4800] if g['row']['ticks'] >= 4800 else []
            elif reason == '2': ticks = [f['arrived_at_enemy_keep'] if f['arrived_at_enemy_keep'] is not None else f['army_peak_tick'] for f in (sol, luna)]
            elif reason == '4': ticks = [g['row']['ticks']]
        result.update((match, tick) for tick in ticks if tick is not None)
    return result


def moment_labels(data, run, reason, match, tick):
    game = next(g for g in data['games'][run] if g['row']['match_id'] == match)
    labels = []
    if run == 'v4' and reason == '1':
        labels.append('Sol army peak')
    elif run == 'v4' and reason == '2':
        labels.append('Sol arrival at enemy keep')
    elif run == 'v4' and reason == '3':
        if tick == game['facts']['seats'][game['players']['luna']]['lord_first_hit']:
            labels.append('Luna lord first hit')
        if tick == game['row']['ticks']:
            labels.append('end')
    elif (run, reason) in (('v4', '4'), ('peace', '4')):
        labels.append('end')
    elif run == 'peace' and reason == '1':
        labels.append('peace cutoff')
    elif run == 'peace' and reason in ('2', '3'):
        for model in ('sol', 'luna'):
            facts = game['facts']['seats'][game['players'][model]]
            arrival = facts['arrived_at_enemy_keep']
            if arrival is not None and tick == arrival:
                labels.append(model.title() + ' arrival at enemy keep')
            if reason == '2' and arrival is None and tick == facts['army_peak_tick']:
                labels.append(model.title() + ' army peak')
    return ', '.join(labels)


def chart_number_text(text):
    """Format numeric tokens in visible chart labels without changing their values."""
    def format_token(match):
        token = match.group().replace(',', '')
        sign = token[0] if token[0] in '+-' else ''
        unsigned = token[len(sign):]
        whole, dot, fraction = unsigned.partition('.')
        whole = f'{int(whole):,}'
        fraction = fraction.rstrip('0')
        return sign + whole + ('.' + fraction if dot and fraction else '')
    return re.sub(r'(?<![\w.,])[-+]?\d[\d,]*(?:\.\d+)?(?![\w.])', format_token, str(text))


def chart_lint(svg):
    """Return issues detectable from SVG coordinates and displayed numeric labels."""
    issues = []
    try:
        x0, y0, width, height = map(float, svg.attrs['viewbox'].replace(',', ' ').split())
        if width <= 0 or height <= 0:
            raise ValueError('empty viewBox')
    except (KeyError, ValueError):
        return ['invalid viewBox']
    def outside(x, y):
        return not (x0 <= x <= x0 + width and y0 <= y <= y0 + height)
    def number(node, key, default=0):
        return float(node.attrs.get(key, default))
    for node in _why_walk(svg):
        try:
            if node.tag == 'text':
                x, y = number(node, 'x'), number(node, 'y')
                anchor = node.attrs.get('text-anchor', 'start')
                # SVG text uses a 16px inherited font; estimate its horizontal box.
                text_width = len(node.text().strip()) * 8
                left = x - (text_width if anchor == 'end' else text_width / 2 if anchor == 'middle' else 0)
                if outside(x, y) or left < x0 or left + text_width > x0 + width:
                    issues.append('text outside viewBox')
                if re.search(r'(?<![\w.])[-+]?\d+\.\d{4,}(?!\d)', node.text()):
                    issues.append('label exceeds three decimal places')
                if chart_number_text(node.text()) != node.text():
                    issues.append('numeric label is not formatted')
            elif node.tag == 'path':
                tokens = re.findall(r'[MmLlHhVvZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?', node.attrs.get('d', ''))
                x = y = start_x = start_y = 0.0
                command = None
                i = 0
                while i < len(tokens):
                    if tokens[i].isalpha():
                        command = tokens[i]
                        i += 1
                        if command in 'Zz':
                            x, y = start_x, start_y
                            continue
                    if command is None:
                        raise ValueError('missing path command')
                    relative = command.islower()
                    if command in 'Hh':
                        value = float(tokens[i]); i += 1
                        x = x + value if relative else value
                    elif command in 'Vv':
                        value = float(tokens[i]); i += 1
                        y = y + value if relative else value
                    elif command in 'MmLl':
                        a, b = float(tokens[i]), float(tokens[i+1]); i += 2
                        x, y = (x+a, y+b) if relative else (a, b)
                        if command in 'Mm':
                            start_x, start_y = x, y
                            command = 'l' if relative else 'L'
                    else:
                        raise ValueError('unsupported path command')
                    if outside(x, y):
                        issues.append('path outside viewBox')
            elif node.tag in ('polyline', 'polygon'):
                points = node.attrs.get('points', '').replace(',', ' ').split()
                if len(points) < 2 or len(points) % 2:
                    raise ValueError('invalid points')
                for i in range(0, len(points), 2):
                    if outside(float(points[i]), float(points[i + 1])):
                        issues.append(node.tag + ' outside viewBox')
            elif node.tag == 'rect':
                x, y = number(node, 'x'), number(node, 'y')
                w, h = number(node, 'width'), number(node, 'height')
                if w < 0 or h < 0 or outside(x, y) or outside(x+w, y+h):
                    issues.append('rect outside viewBox')
            elif node.tag in ('circle', 'ellipse'):
                x, y = number(node, 'cx'), number(node, 'cy')
                rx = number(node, 'r') if node.tag == 'circle' else number(node, 'rx')
                ry = rx if node.tag == 'circle' else number(node, 'ry')
                if rx < 0 or ry < 0 or outside(x-rx, y-ry) or outside(x+rx, y+ry):
                    issues.append('shape outside viewBox')
        except (ValueError, IndexError):
            issues.append('invalid geometry')
    return issues


def check_page(page_path, data, html=None):
    """Compare rendered page content and links to freshly collected source facts."""
    page_path = Path(page_path)
    if html is None:
        html = page_path.read_text(encoding='utf-8')
    parser = _WhyParser()
    parser.feed(html)
    nodes = list(_why_walk(parser.root))
    errors = []
    specs = chart_specs(data)
    chart_nodes = [n for n in nodes if n.tag == 'script' and 'data-chart' in n.attrs]
    chart_bad = []
    for node in chart_nodes:
        ident = node.attrs['data-chart']
        try:
            observed = json.loads(node.text())
        except ValueError:
            observed = None
        if ident not in specs or observed != specs[ident]:
            chart_bad.append(ident)
    if len(chart_nodes) != len(specs) or len({n.attrs['data-chart'] for n in chart_nodes}) != len(specs):
        chart_bad.append('missing-or-duplicate')
    required_chart_kinds = {'time', 'timing', 'orders', 'map', 'reason-1.1', 'reason-1.2', 'reason-1.3', 'reason-1.4', 'reason-2.1', 'reason-2.2', 'reason-2.3', 'reason-2.4'}
    missing_kinds = sorted(required_chart_kinds - {spec['kind'] for spec in specs.values()})
    if missing_kinds:
        errors.append('missing-chart-kinds:' + ','.join(missing_kinds))
    figures = [n for n in nodes if n.tag == 'figure' and 'chart' in n.attrs.get('class', '').split()]
    chart_lint_bad = 0
    def tree(node):
        return (node.tag, node.attrs, [child if isinstance(child, str) else tree(child) for child in node.children])
    for figure in figures:
        descendants = list(_why_walk(figure))
        # Every chart has a wide and a narrow (phone) variant; both are linted
        # and both are compared to a fresh render below.
        svgs = [n for n in descendants if n.tag == 'svg']
        ids = [n.attrs.get('id') for n in svgs]
        variants = [n.attrs.get('data-variant') for n in svgs]
        if (len(ids) != 2 or ids[0] not in specs or ids[1] != ids[0] + '-narrow' or variants != ['wide', 'narrow']
                or not any(n.tag == 'details' and any(c.tag == 'table' for c in _why_walk(n)) for n in descendants)):
            chart_lint_bad += 1
            continue
        if any(chart_lint(svg) for svg in svgs):
            chart_lint_bad += 1
            continue
        reference = _WhyParser()
        reference.feed(render_chart(specs[ids[0]]))
        expected_figure = next(n for n in _why_walk(reference.root) if n.tag == 'figure')
        if tree(figure) != tree(expected_figure):
            chart_lint_bad += 1
            chart_bad.append(ids[0])
    chart_lint_bad += abs(len(figures) - len(specs))
    chart_bad = sorted(set(chart_bad))
    print(f"CHARTS checked={len(chart_nodes)} mismatched={len(chart_bad)} kinds={','.join(sorted({s['kind'] for s in specs.values()}))}")
    if chart_bad:
        errors.append('chart:' + ','.join(chart_bad))
    print(f'CHART-LINT ok={max(0, len(figures)-chart_lint_bad)} bad={chart_lint_bad}')
    if chart_lint_bad:
        errors.append('chart-lint')
    # A generated page is deterministic. Compare the entire document as well as
    # checking individual facts, so edited prose, hidden spans, and chart paths
    # cannot evade the structured checks.
    if html != render(data):
        errors.append('page-content')
    keyed = [n for n in nodes if 'data-n' in n.attrs]
    scripts = [n for n in nodes if n.tag == 'script' and n.attrs.get('id') == 'why-data']
    try:
        if len(scripts) != 1:
            raise ValueError('expected one data block')
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('duplicate key ' + key)
                result[key] = value
            return result
        embedded = json.loads(scripts[0].text(), object_pairs_hook=unique)
        if not isinstance(embedded, dict):
            raise ValueError('data block is not an object')
    except (ValueError, TypeError) as exc:
        embedded = {}
        errors.append('invalid-data-block')
    expected = data['numbers']
    mismatch = []
    for node in keyed:
        key = node.attrs['data-n']
        if key not in expected or key not in embedded or embedded[key] != expected[key] or (node.text().strip() != display_number(expected[key], key) or node.attrs.get('title') != str(expected[key])):
            mismatch.append(key)
    for key in set(expected) | set(embedded):
        if key not in expected or key not in embedded or embedded[key] != expected[key] or not any(n.attrs['data-n'] == key for n in keyed):
            mismatch.append(key)
    mismatch = sorted(set(mismatch))
    print(f'NUMBERS checked={len(keyed)} mismatched={len(mismatch)}')
    if mismatch:
        errors.append('numbers:' + ','.join(mismatch))

    # Remove keyed values, quoted source text and names with declared digits only.
    allow = re.compile(r'(?<![A-Za-z0-9])(?:GPT-6\.1(?: Sol)?|GPT-6(?: Luna)?|codex/gpt-6\.1-sol|codex/gpt-6-luna|mvm-ltn-peace-v4|mvm-ltn-v4|cdx-h2h(?:-s[0-9]+-(?:sol|luna)-p[12])?|cdx-peace(?:-s[0-9]+-(?:sol|luna)-p[12])?|R2c|v4)(?![A-Za-z0-9])', re.I)
    def stray_text(node):
        if node.tag in {'script', 'style', 'head', 'title'} or 'data-n' in node.attrs or 'data-quote-match' in node.attrs or 'data-chart-label' in node.attrs or 'data-turn-piece' in node.attrs or 'data-turn-heading' in node.attrs or 'data-turn-summary' in node.attrs or 'hidden' in node.attrs or node.attrs.get('aria-hidden') == 'true':
            return ''
        return ' '.join(c if isinstance(c, str) else stray_text(c) for c in node.children)
    remaining = allow.sub('', stray_text(parser.root))
    stray = re.findall(r'[0-9]', remaining)
    print(f'STRAY-DIGITS {len(stray)}')
    if stray:
        errors.append('stray-digit:' + ','.join(stray))

    quotes = [n for n in nodes if 'data-quote-match' in n.attrs]
    source_quotes = data['quotes']
    verified = 0
    for q in quotes:
        a = q.attrs
        text = q.text().strip()
        valid = any(str(src['match']) == a.get('data-quote-match') and str(src['player']) == a.get('data-quote-player') and str(src['turn']) == a.get('data-quote-turn') and text and len(text) <= 200 and text in src['text'] for src in source_quotes)
        verified += bool(valid)
    print(f'QUOTES on_page={len(quotes)} verified={verified}')
    if verified != len(quotes):
        errors.append('quotes')

    links = [n for n in nodes if n.tag == 'a' and n.attrs.get('href', '').startswith('reports/')]
    good_links = set()
    for link in links:
        href = link.attrs['href']
        parts = urlsplit(href)
        match = re.fullmatch(r'reports/([^/]+)\.html', parts.path)
        tick = re.fullmatch(r't=([0-9]+)', parts.fragment)
        if match and tick and not parts.query and match.group(1) in data['matches'] and int(tick.group(1)) <= data['matches'][match.group(1)] and (page_path.parent / parts.path).is_file():
            good_links.add(id(link))
    print(f'LINKS ok={len(good_links)} bad={len(links)-len(good_links)}')
    if not links or len(good_links) != len(links):
        errors.append('links')

    reasons = {}
    unlinked = 0
    for question in ('v4', 'peace'):
        sections = [n for n in nodes if n.attrs.get('data-question') == question]
        reasons[question] = [n for section in sections for n in _why_walk(section) if 'data-reason' in n.attrs]
        if len(sections) != 1 or {n.attrs.get('data-reason') for n in reasons[question]} != {'1', '2', '3', '4'} or len(reasons[question]) != 4:
            errors.append('reasons-' + question)
        required = {
            ('v4', '1'): ('recruit_gold.median', 'recruit_gold.min', 'recruit_gold.max', 'gold_early.median', 'army_peak.median'),
            ('v4', '2'): ('arrivals', 'arrival.median', 'losses.home', 'losses.field', 'losses.enemy keep', 'home_loss_percent', 'field_loss_percent'),
            ('v4', '3'): ('hit_games', 'first_hit.median', 'lord_moves.median'),
            ('v4', '4'): ('recruits.mercenaries.percent', 'recruits.trained.percent'),
            ('peace', '1'): ('recruit_gold.median', 'trade_gold.median', 'bought_games', 'economy_buildings.median', 'gold_at_most_200'),
            ('peace', '2'): ('recruits.ranged.percent', 'field_loss_percent', 'arrivals', 'hit_games', 'lowest_lord_health_end'),
            ('peace', '3'): ('first_attack.min', 'first_attack.max', 'arrival.min', 'arrival.max'),
            ('peace', '4'): ('enclosed_early', 'enclosed_end', 'wall_tiles.min', 'wall_tiles.max', 'build_orders.wall', 'build_orders.gatehouse', 'build_orders.large_gatehouse', 'defence_buildings.median', 'no_added_walls'),
        }
        for reason in reasons[question]:
            descendants = list(_why_walk(reason))
            ident = reason.attrs.get('data-reason')
            needed = {f'{question}.{model}.{measure}' for model in ('sol', 'luna') for measure in required.get((question, ident), ())}
            extra_required = {
                ('v4', '1'): ('v4.sol_larger_army', 'v4.luna.gold_at_least_1200', 'v4.sol.gold_at_most_150'),
                ('v4', '3'): ('v4.luna.first_hit_within_30', 'v4.luna.dead_last_beyond_30'),
                ('v4', '4'): ('v4.wins.no_horse_archer.min', 'v4.wins.no_horse_archer.max', 'v4.wins.horse_archer.min', 'v4.wins.horse_archer.max', 'v4.wins.no_horse_archer.count', 'v4.wins.horse_archer.count', 'v4.recruit_mix_overlap_percent'),
                ('peace', '1'): tuple(f'{run}.{model}.{measure}' for run in ('v4', 'peace') for model in ('sol', 'luna') for measure in (('recruit_gold.median', 'trade_gold.median', 'recruits.per_game') if run == 'v4' else ('recruits.per_game',))),
                ('peace', '2'): ('v4.sol.recruits.mercenaries.percent',),
                ('peace', '3'): ('peace.ticks_after_arrival.min', 'peace.ticks_after_arrival.max', 'v4.arrival_to_kill.median'),
                ('peace', '4'): ('peace.no_wall_most_gold',),
            }
            needed.update(extra_required.get((question, ident), ()))
            for model in ('sol', 'luna'):
                for measure in required.get((question, ident), ()):
                    if measure.endswith('.median'):
                        sample = f'{question}.{model}.{measure[:-7]}.n'
                        if sample in data['all_numbers'] and data['all_numbers'][sample] < 3:
                            needed.add(sample)
                    if measure in ('gold_at_most_200', 'enclosed_early'):
                        needed.add(f'{question}.{model}.early_samples')
                    elif measure in ('arrivals', 'hit_games', 'bought_games', 'enclosed_end', 'no_added_walls', 'lord_deaths'):
                        needed.add(f'{question}.games')
                    if measure.startswith('losses.'):
                        needed.add(f'{question}.{model}.losses.total')
                    if measure in ('recruits.mercenaries', 'recruits.trained', 'recruits.ranged'):
                        needed.add(f'{question}.{model}.recruits.total')
            if (question, ident) == ('peace', '3') and data['all_numbers']['v4.arrival_to_kill.n'] < 3:
                needed.add('v4.arrival_to_kill.n')
            if (question, ident) == ('peace', '1'):
                for run in ('v4', 'peace'):
                    for model in ('sol', 'luna'):
                        sample = f'{run}.{model}.recruit_gold.n'
                        if data['all_numbers'][sample] < 3:
                            needed.add(sample)
            if (question, ident) == ('peace', '4'):
                needed.update(f"peace.seat.{g['row']['match_id']}.{model}.{measure}"
                              for g in data['games']['peace'] for model in ('sol', 'luna')
                              for measure in ('wall_orders', 'wall_order_tiles', 'wall_tiles', 'wall_tiles_not_stockpile', 'wall_tiles_not_stockpile_above_initial'))
            def visible_reason_nodes(node, hidden=False):
                style = re.sub(r'\s+', '', node.attrs.get('style', '').lower())
                hidden = (hidden or 'hidden' in node.attrs
                          or node.attrs.get('aria-hidden', '').lower() == 'true'
                          or 'display:none' in style or 'visibility:hidden' in style)
                if not hidden:
                    yield node
                for child in node.children:
                    if not isinstance(child, str):
                        yield from visible_reason_nodes(child, hidden)

            visible = list(visible_reason_nodes(reason))
            present = {n.attrs['data-n'] for n in visible if 'data-n' in n.attrs}
            missing = sorted(needed - present)
            if missing:
                errors.append('reason-measures-' + question + '-' + str(ident) + ':' + ','.join(missing))
            verdicts = [n for n in visible if 'data-verdict' in n.attrs]
            if (len(verdicts) != 1 or not verdicts[0].text().strip()
                    or 'Not fully assessed' in verdicts[0].text()):
                errors.append('reason-verdict-' + question + '-' + str(ident))
            if not reason.text().strip() or not any('data-n' in n.attrs for n in descendants):
                errors.append('empty-reason-' + question)
            valid = [n for n in descendants if id(n) in good_links]
            if not valid:
                unlinked += 1
            observed = set()
            for link in valid:
                match = re.fullmatch(r'reports/([^/]+)\.html', urlsplit(link.attrs['href']).path).group(1)
                tick = int(urlsplit(link.attrs['href']).fragment[2:])
                observed.add((match, tick))
            required_moments = required_links(data, question, reason.attrs.get('data-reason'))
            if observed != required_moments:
                errors.append('reason-moments-' + question + '-' + str(reason.attrs.get('data-reason')))
            if (question, reason.attrs.get('data-reason')) == ('peace', '3') and required_moments:
                earliest = min(required_moments, key=lambda moment: (moment[1], moment[0]))
                if earliest not in observed:
                    errors.append('reason-earliest-arrival-peace-3')
    print(f"REASONS v4={len(reasons['v4'])} peace={len(reasons['peace'])}")
    print(f'UNLINKED-REASONS {unlinked}')
    if unlinked:
        errors.append('unlinked-reasons')
    required_fields = {'economy', 'army', 'attack', 'damage', 'hp', 'end'}
    for rule in ('v4', 'peace'):
        timelines = [n for n in nodes if n.attrs.get('data-timeline') == rule]
        timeline = timelines[0] if len(timelines) == 1 else _WhyNode()
        descendants = list(_why_walk(timeline))
        fields = {n.attrs.get('data-field') for n in descendants} & required_fields
        tq = [n for n in descendants if 'data-quote-match' in n.attrs]
        match = timeline.attrs.get('data-match', '')
        pick = 'rule' if match and match == data['picks'][rule] else 'other'
        print(f'TIMELINE rule={rule} match={match} fields={len(fields)}/6 quotes={len(tq)} pick={pick}')
        field_nodes = [n for n in descendants if n.attrs.get('data-field') in required_fields]
        field_keys = {'economy': ('population', 'gold'), 'army': ('army',), 'attack': ('attack',), 'damage': ('hit',), 'hp': ('hp',)}
        empty = any(not n.text().strip() for n in field_nodes)
        for name in required_fields:
            expected_keys = ({f'{rule}.timeline.end'} if name == 'end' else
                             {f'{rule}.timeline.{model}.{key}' for model in ('sol', 'luna') for key in field_keys[name]})
            if name == 'economy':
                expected_keys.add('measure.early_tick')
            observed_keys = {child.attrs['data-n'] for n in field_nodes if n.attrs.get('data-field') == name for child in _why_walk(n) if 'data-n' in child.attrs}
            empty |= observed_keys != expected_keys
        distinct = {(n.attrs.get('data-quote-player'), n.attrs.get('data-quote-turn')) for n in tq}
        game = next((g for g in data['games'][rule] if g['row']['match_id'] == match), None)
        story_links = {(re.fullmatch(r'reports/([^/]+)\.html', urlsplit(n.attrs['href']).path).group(1), int(urlsplit(n.attrs['href']).fragment[2:])) for n in descendants if n.tag == 'a' and id(n) in good_links}
        expected_story_links = {(match, tick) for note in timeline_notes(game) for tick in note['moment_ticks']} if game else set()
        if story_links != expected_story_links:
            errors.append('timeline-moments-' + rule)
        allowed = {}
        if game:
            for note in timeline_notes(game):
                text = note_excerpt(note['text'])
                allowed[(str(note['player']), str(note['turn']))] = text
        bad_quote = any(allowed.get((n.attrs.get('data-quote-player'), n.attrs.get('data-quote-turn'))) != n.text().strip() for n in tq)
        if len(fields) != 6 or empty or len(distinct) < 3 or bad_quote or pick != 'rule' or any(n.attrs.get('data-quote-match') != match for n in tq):
            errors.append('timeline-' + rule)
    limits = [n for n in nodes if 'data-limit' in n.attrs]
    limit_names = {n.attrs['data-limit'] for n in limits}
    print(f'LIMITS {min(len(limit_names), 7)}/7')
    if limit_names != {'games', 'stop', 'codex', 'orders', 'lost', 'unmeasured', 'scope'} or any(not n.text().strip() for n in limits):
        errors.append('limits')
    game, chosen = selected_attack_turn(data)
    turn_nodes = [n for n in nodes if 'data-turn-piece' in n.attrs]
    turn_meta = next((n for n in nodes if 'data-turn-match' in n.attrs), None)
    match = turn_meta.attrs.get('data-turn-match', '') if turn_meta else ''
    player = turn_meta.attrs.get('data-turn-player', '') if turn_meta else ''
    turn = turn_meta.attrs.get('data-turn-number', '') if turn_meta else ''
    pieces = []
    if chosen:
        state = chosen.get('saw', {}).get('state', {})
        fields = {key: state.get(key) for key in ('tick', 'gold', 'population', 'popularity')}
        fields['own_unit_count'] = sum(group['count'] for group in state.get('my_units', {}).values())
        fields['enemy_units_in_view'] = state.get('enemy_units_total', len(state.get('enemy_units', [])))
        pieces.append(json.dumps(fields, ensure_ascii=False, sort_keys=True))
        for message in chosen.get('exchange', []):
            for call in message.get('tool_calls', []):
                function = call.get('function', {})
                pieces.append(str(function.get('name', '')) + ' ' + str(function.get('arguments', '')))
            if message.get('role') == 'tool':
                pieces.append(str(message.get('content', '')))
        pieces.append(str(chosen.get('note') or ''))
    headings = [n for n in nodes if 'data-turn-heading' in n.attrs]
    tick = chosen.get("saw", {}).get("state", {}).get("tick") if chosen else None
    model = str(chosen.get("model")) if chosen else ""
    expected_heading = f"Example turn {turn} at tick {display_number(tick)} — {model}, player {player}, match {match}"
    if len(headings) != 1 or headings[0].text() != expected_heading:
        errors.append('turn-heading')
    verified_turn = sum(node.attrs.get('data-turn-piece') == str(i) and node.text() == piece
                        for i, (node, piece) in enumerate(zip(turn_nodes, pieces)))
    print(f'TURN match={match} player={player} turn={turn} pieces={len(turn_nodes)} verified={verified_turn}')
    if (not chosen or not game or match != game['row']['match_id'] or player != str(chosen.get('player'))
            or turn != str(chosen.get('turn')) or len(turn_nodes) != len(pieces) or verified_turn != len(pieces)):
        errors.append('turn')
    def page_prose(node, excluded=False):
        excluded = excluded or node.tag in {'script', 'style', 'head', 'table', 'svg', 'pre', 'q'} or 'data-turn-piece' in node.attrs
        if excluded:
            return ''
        if node.tag in {'p', 'h1', 'h2', 'h3', 'figcaption', 'summary', 'li'}:
            return node.text() + ' '
        return ''.join(page_prose(child) for child in node.children if isinstance(child, _WhyNode))
    text_body = page_prose(parser.root)
    term_definitions = {
        'tick': 'A tick is', 'seat': 'A seat is', 'pair': 'A pair is',
        'lord': 'A lord is', 'peace rule': 'The peace rule',
        'mercenary': 'A mercenary is', 'enclosed keep': 'An enclosed keep',
    }
    def defined_before_use(term, definition):
        first = re.search(r'\b' + re.escape(term) + r'\b', text_body, re.I)
        declared = re.search(re.escape(definition), text_body, re.I)
        return bool(first and declared and declared.start() <= first.start() < declared.end())
    term_ok = sum(defined_before_use(term, definition) for term, definition in term_definitions.items())
    print(f'TERMS {term_ok}/7')
    if term_ok != 7 or not defined_before_use('accepted', 'An accepted order passed') or not defined_before_use('refused', 'A refused order did not'):
        errors.append('terms')
    def prose_blocks(node):
        blocks = {'p', 'h1', 'h2', 'h3', 'figcaption', 'summary', 'li'}
        excluded = {'script', 'style', 'head', 'table', 'svg', 'pre', 'q'}
        result, current = [], []
        def flush():
            text = ''.join(current).strip()
            if text:
                result.append(text)
            current.clear()
        def walk(part, in_block=False):
            if isinstance(part, str):
                if in_block:
                    current.append(part)
                return
            if part.tag in excluded or 'data-turn-piece' in part.attrs or 'data-quote-match' in part.attrs:
                return
            boundary = part.tag in blocks
            if boundary:
                flush()
            for child in part.children:
                walk(child, in_block or boundary)
            if boundary:
                flush()
        walk(node)
        return result
    sentences = [part for text in prose_blocks(parser.root) for part in re.split(r'(?<=[.!?])\s+', text) if part.strip()]
    lengths = [len(re.findall(r"[\w]+(?:[’'-][\w]+)*", sentence)) for sentence in sentences]
    mean = sum(lengths) / len(lengths) if lengths else 0
    maximum = max(lengths, default=0)
    banned = sum(text_body.lower().count(phrase) for phrase in ('falsified', 'declared matching test', 'not fully assessed'))
    print(f'PROSE sentences={len(sentences)} mean={mean:.1f} max={maximum} banned={banned}')
    if not sentences or mean > 20 or maximum > 40 or banned:
        errors.append('prose')
    evidence = [r for run in reasons.values() for r in run]
    first3 = 0
    collapsed = 0
    reference = _WhyParser()
    reference.feed(render(data))
    for run, run_reasons in reasons.items():
        for reason in run_reasons:
            expected = next((n for n in _why_walk(reference.root) if n.attrs.get('data-question') == run), None)
            expected_reason = next((n for n in _why_walk(expected) if n.attrs.get('data-reason') == reason.attrs.get('data-reason')), None) if expected else None
            def evidence_blocks(node):
                if node is None:
                    return []
                children = node.children
                start = next((i for i, n in enumerate(children) if isinstance(n, _WhyNode) and n.tag == 'p' and n.text() == 'Strongest examples'), None)
                return [tree(n) for n in children[start:] if isinstance(n, _WhyNode)] if start is not None else []
            if expected_reason and evidence_blocks(reason) == evidence_blocks(expected_reason) and evidence_blocks(reason):
                first3 += 1
            if any(n.tag == 'details' and any(c.tag == 'summary' and 'Show all' in c.text() for c in _why_walk(n)) for n in _why_walk(reason)):
                collapsed += 1
    print(f'EVIDENCE reasons={len(evidence)} first3={first3} collapsed={collapsed}')
    if len(evidence) != 8 or first3 != 8 or collapsed != 8:
        errors.append('evidence')
    verdict_ok = 0
    for question in ('v4', 'peace'):
        for reason in reasons[question]:
            verdict_nodes = [n for n in _why_walk(reason) if 'data-verdict' in n.attrs]
            expected_verdict, expected_test = reason_verdict(data, question, reason.attrs['data-reason'])
            if expected_verdict != 'Not assessed' and len(verdict_nodes) == 1 and verdict_nodes[0].text().strip().startswith(expected_verdict + ': ') and expected_test in reason.text():
                verdict_ok += 1
    draw_verdicts = [n for n in nodes if 'data-context-verdict' in n.attrs]
    draw_expected = 'Holds.' if data['numbers']['v4.draws_among_largest_luna_populations'] == data['numbers']['v4.draws'] else 'Does not hold.'
    if len(draw_verdicts) != 1 or not draw_verdicts[0].text().startswith(draw_expected):
        errors.append('draw-verdict')
    print(f'VERDICTS {verdict_ok}/8')
    if verdict_ok != 8:
        errors.append('verdicts')
    sections = [n.attrs['data-section'] for n in nodes if 'data-section' in n.attrs]
    section_order = ['summary', 'turn', 'stories', 'models', 'reasons', 'limits']
    section_ok = sum(a == b for a, b in zip(sections, section_order))
    print(f'SECTIONS {section_ok}/6')
    if sections != section_order:
        errors.append('sections')
    if errors:
        print('WHY-CHECK FAIL ' + ' '.join(errors))
        return False
    print('WHY-CHECK PASS')
    return True


def check(args):
    import contextlib
    import io
    data = collect(args)
    path = Path(args.page)
    original = path.read_text()
    if not args.tamper_number and not args.tamper_digit and not args.tamper_chart:
        return 0 if check_page(path, data, original) else 1
    with contextlib.redirect_stdout(io.StringIO()) as baseline_output:
        baseline_ok = check_page(path, data, original)
    caught = 0
    if args.tamper_number:
        altered, count = re.subn(r'(<[^>]+data-n="[^"]+"[^>]*>)([^<]+)', lambda m: m.group(1) + m.group(2) + "9", original, count=1)
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            ok = check_page(path, data, altered) if count else True
        lines = capture.getvalue().splitlines()
        for line in lines:
            if line.startswith("WHY-CHECK FAIL"):
                print(line)
        caught += bool(not ok and any(line.startswith('WHY-CHECK FAIL') and 'numbers:' in line for line in lines))
    if args.tamper_digit:
        altered, count = re.subn(r'(<body[^>]*>)', r'\g<1>9', original, count=1, flags=re.I)
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            ok = check_page(path, data, altered) if count else True
        lines = capture.getvalue().splitlines()
        for line in lines:
            if line.startswith("WHY-CHECK FAIL"):
                print(line)
        caught += bool(not ok and any(line.startswith('WHY-CHECK FAIL') and 'stray-digit:' in line for line in lines))
    if args.tamper_chart:
        def change_chart(match):
            payload = json.loads(match.group(2))
            for series in payload['series']:
                if series['points']:
                    series['points'][0][1] += 1
                    break
            return match.group(1) + json.dumps(payload, sort_keys=True, separators=(',', ':')) + match.group(3)
        altered, count = re.subn(r'(<script type="application/json" data-chart="[^"]+">)(.*?)(</script>)', change_chart, original, count=1)
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            ok = check_page(path, data, altered) if count else True
        lines = capture.getvalue().splitlines()
        for line in lines:
            if line.startswith('WHY-CHECK FAIL'):
                print(line)
        caught += bool(not ok and any(line.startswith('WHY-CHECK FAIL') and 'chart:' in line for line in lines))
    total = int(args.tamper_number) + int(args.tamper_digit) + int(args.tamper_chart)
    print(f"TAMPER-CAUGHT {caught}/{total}")
    if not baseline_ok:
        print('WHY-CHECK BASELINE FAIL')
    return 0 if caught == total and baseline_ok else 1


"""Render source-backed why-page content; imported only during development."""
import html
import json


NARROW_WIDTH = 360  # Phone variant width in SVG units; 16-unit text reads >= 15 px at 343 px.


def narrow_label(ident, x, y, text, anchor='start'):
    """Return one chart-labelled SVG text element for a narrow chart.

    Args:
        ident: Chart id; tags the label as chart-verified.
        x: Anchor x in SVG units.
        y: Baseline y in SVG units.
        text: Label text; floats are shown with at most two decimals.
        anchor: SVG text-anchor value.

    Returns:
        The ``<text>`` element as a string.
    """
    if isinstance(text, float):
        text = f'{text:.2f}'
    esc = html.escape(str(ident), quote=True)
    return (f'<text data-chart-label="{esc}" x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="currentColor">'
            f'{html.escape(chart_number_text(text), quote=True)}</text>')


def narrow_svg(ident, height, aria, body, viewbox=None):
    """Wrap narrow chart marks in an SVG element marked as the phone variant.

    Args:
        ident: Chart id; the SVG id is ``<ident>-narrow``.
        height: viewBox height in SVG units.
        aria: Accessible label, the same as the wide variant's.
        body: List of SVG element strings.
        viewbox: Optional explicit viewBox, for charts in map coordinates.

    Returns:
        The ``<svg>`` element as a string.
    """
    viewbox = viewbox or f'0 0 {NARROW_WIDTH} {height}'
    return (f'<svg id="{html.escape(str(ident), quote=True)}-narrow" data-variant="narrow" viewBox="{viewbox}" '
            f'role="img" aria-label="{html.escape(str(aria), quote=True)}">' + ''.join(body) + '</svg>')


def narrow_reason1_svg(spec):
    """Render a v4 reason chart for phones: labels above rows, legends on top.

    Args:
        spec: A reason-1 chart spec from ``reason1_specs``.

    Returns:
        The narrow ``<svg>`` element as a string; same marks and values as the wide one.
    """
    ident, rows, form = spec['id'], spec['rows'], spec['form']
    out = []
    label = lambda x, y, text, anchor='start': out.append(narrow_label(ident, x, y, text, anchor))
    def circle(x, y, filled=True):
        out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="{("var(--chart-main)" if filled else "var(--page)")}" stroke="var(--chart-main)" stroke-width="2"/>')
    def triangle(x, y):
        out.append(f'<path d="M{x:.2f} {y-6:.2f} l-6 11 h12 Z" fill="var(--chart-muted)" stroke="var(--chart-muted)"/>')
    left, right = 84, NARROW_WIDTH - 16
    if form == 'paired':
        thresholds = spec.get('thresholds', [])
        values = [r[k] for r in rows for k in ('Sol', 'Luna') if r[k] is not None] + thresholds
        maximum = max(values + [1]); x = lambda v: left + (right-left)*v/maximum
        top = 35 + 18 * max(0, len(thresholds) - 1)
        height = top + 26 * len(rows) + 20
        for i, threshold in enumerate(thresholds):
            # Stagger reference labels so close lines keep readable numbers.
            out.append(f'<path d="M{x(threshold):.2f} {20 + 18*i} V{height-35}" stroke="currentColor" stroke-dasharray="4 4"/>')
            half = 4.5 * len(chart_number_text(threshold))
            label(min(max(x(threshold), half + 2), NARROW_WIDTH - half - 2), 15 + 18*i, threshold, 'middle')
        for i, r in enumerate(rows):
            y = top + i*26; label(left-10, y+5, f'Game {i+1}', 'end')
            if r['Sol'] is not None and r['Luna'] is not None:
                out.append(f'<path d="M{x(r["Sol"]):.2f} {y} H{x(r["Luna"]):.2f}" stroke="currentColor"/>')
            if r['Sol'] is not None: circle(x(r['Sol']), y)
            if r['Luna'] is not None: triangle(x(r['Luna']), y)
        label(left, height-10, '0'); label(right, height-10, maximum, 'end'); label((left+right)/2, height-10, 'Gold', 'middle')
    elif form == 'stack':
        cats = spec['categories']
        left, right = 8, NARROW_WIDTH - 8
        height = 10
        for r in rows:
            y = height + 12; label(left, y, r['model']); total = sum(r[k] for k in cats); pos = left
            label(left, y + 22, '0%'); label(right, y + 22, '100%', 'end')
            bar = y + 30
            segments = []
            for j, k in enumerate(cats):
                val = r[k]; w = (right-left)*val/total if total else 0
                if w:
                    pattern = ('none', '5 2', '1 2', '8 2 1 2')[j % 4]
                    out.append(f'<rect x="{pos:.2f}" y="{bar}" width="{w:.2f}" height="24" fill="var(--chart-band)" stroke="currentColor" stroke-width="2" stroke-dasharray="{pattern}"/>')
                    segments.append((pos + w/2, k, val))
                pos += w
            # Labels list under the bar, rightmost segment first; each hangs off a
            # vertical leader from its segment so leaders do not cross other labels.
            for n, (cx, k, val) in enumerate(reversed(segments)):
                ly = bar + 50 + n*22
                out.append(f'<path d="M{cx:.2f} {bar+24}V{ly-5}" fill="none" stroke="currentColor" stroke-width="1"/>')
                text = f'{k}: {val}'
                if cx + 6 + 9*len(text) <= right:
                    label(cx + 6, ly, text)
                else:
                    label(cx - 6, ly, text, 'end')
            height = bar + 40 + 22*len(segments)
    elif form == 'scatter':
        left, top = 64, 40
        bottom = top + 250; height = bottom + 50
        maximum = max([r[k] for r in rows for k in ('first', 'last') if r[k] is not None] + [30, 1])
        x = lambda v: left+(right-left)*v/maximum; y = lambda v: bottom-(bottom-top)*v/maximum
        for a in (f'M{x(30):.2f} {top}V{bottom}', f'M{left} {y(30):.2f}H{right}'):
            out.append(f'<path d="{a}" stroke="currentColor" stroke-dasharray="4 4"/>')
        for r in rows:
            if r['first'] is not None and r['last'] is not None: circle(x(r['first']), y(r['last']), r['died'])
        out.append(f'<path d="M{left} {top}V{bottom}H{right}" fill="none" stroke="currentColor"/>')
        label(8, 20, 'Last distance (units)')
        label(left-6, top+5, maximum, 'end'); label(left-6, bottom, '0', 'end')
        label(left, bottom+20, '0'); label(right, bottom+20, maximum, 'end')
        label((left+right)/2, bottom+42, 'First hit distance (units)', 'middle')
    else:
        left = 50; height = 150
        maximum = max([r['ticks'] for r in rows] + [1]); x = lambda v: left+(right-left)*v/maximum
        for i, group in enumerate(('Yes', 'No')):
            y = 30 + i*45; label(left-10, y+5, group, 'end')
            for r in rows:
                if r['group'] == group:
                    (circle if group == 'Yes' else triangle)(x(r['ticks']), y)
        label(left, height-30, '0'); label(right, height-30, maximum, 'end'); label((left+right)/2, height-8, 'End tick', 'middle')
    return narrow_svg(ident, height, spec['title'], out)


# Temporary chart helper. Integrate into tools/mvm_why.py; requires html, json, statistics.
# Reason charts: merge these functions into mvm_why.py. Requires html and json.
def reason1_specs(data):
    games = data["games"]["v4"]
    specs = {}
    def add(ident, title, form, rows, **extra):
        specs[ident] = dict(id=ident, kind="reason-" + ident.split("-")[1], title=title, form=form, rows=rows, **extra)
    add("reason-1.1-recruit", "Recruit gold by game", "paired", [dict(game=g["row"]["match_id"], Sol=g["measures"]["sol"]["recruit_gold"], Luna=g["measures"]["luna"]["recruit_gold"]) for g in games])
    add("reason-1.1-gold", "Gold at tick 4,800", "paired", [dict(game=g["row"]["match_id"], **{m.title(): (g["snapshots"][m]["early"] or {}).get("gold") for m in ("sol", "luna")}) for g in games], thresholds=[150, 1200])
    add("reason-1.2-losses", "Where soldiers died", "stack", [dict(model=m.title(), **{p: sum(g["facts"]["seats"][g["players"][m]]["lost_at"][p] for g in games) for p in ("home", "field", "enemy keep")}) for m in ("sol", "luna")], categories=["home", "field", "enemy keep"])
    add("reason-1.3-distance", "Luna lord distance at first hit and last sample", "scatter", [dict(game=g["row"]["match_id"], first=g["measures"]["luna"]["hit_distance"], last=g["measures"]["luna"]["last_lord_distance"], died=g["facts"]["seats"][g["players"]["luna"]]["lord_health_end"] == 0) for g in games if g["measures"]["luna"]["hit_distance"] is not None and g["measures"]["luna"]["last_lord_distance"] is not None], thresholds=[30])
    units = sorted({unit for g in games for m in ("sol", "luna") for unit in g["measures"][m]["recruits"]})
    add("reason-1.4-units", "Recruit mix by unit type", "stack", [dict(model=m.title(), **{unit: sum(g["measures"][m]["recruits"].get(unit, 0) for g in games) for unit in units}) for m in ("sol", "luna")], categories=units)
    add("reason-1.4-wins", "Sol win end ticks by horse archers recruited", "strip", [dict(game=g["row"]["match_id"], ticks=g["row"]["ticks"], group="Yes" if g["measures"]["sol"]["recruits"].get("horse_archer", 0) else "No") for g in games if g["row"]["winner"] == g["players"]["sol"]])
    return specs


def render_reason1_chart(spec):
    esc = lambda v: html.escape(str(v), quote=True)
    ident, rows, form = spec["id"], spec["rows"], spec["form"]
    width, left, right = 720, 190, 480 if form == "stack" else 690
    height = max(180, 75 + 26 * (len(rows) if form == "paired" else 2))
    if form == "stack":
        height = 100 + len(rows) * (60 + 22 * len(spec["categories"]))
    svg = [f'<svg id="{esc(ident)}" data-variant="wide" viewBox="0 0 {width} {height}" role="img" aria-label="{esc(spec["title"])}">']
    def label(x,y,text,anchor="start"):
        if isinstance(text, float):
            text = f"{text:.2f}"
        svg.append(f'<text data-chart-label="{esc(ident)}" x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}" fill="currentColor">{esc(chart_number_text(text))}</text>')
    def circle(x,y,filled=True):
        svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="{("var(--chart-main)" if filled else "var(--page)")}" stroke="var(--chart-main)" stroke-width="2"/>')
    def triangle(x,y):
        svg.append(f'<path d="M{x:.2f} {y-6:.2f} l-6 11 h12 Z" fill="var(--chart-muted)" stroke="var(--chart-muted)"/>')
    legend = ""
    if form == "paired":
        values = [r[k] for r in rows for k in ("Sol", "Luna") if r[k] is not None] + spec.get("thresholds", [])
        maximum = max(values + [1]); x = lambda v: left + (right-left)*v/maximum
        for threshold in spec.get("thresholds", []):
            svg.append(f'<path d="M{x(threshold):.2f} 20 V{height-35}" stroke="currentColor" stroke-dasharray="4 4"/>'); label(x(threshold), 15, threshold, "middle")
        for i, r in enumerate(rows):
            y = 35+i*26; label(left-10,y+4,f"Game {i+1}","end")
            if r["Sol"] is not None and r["Luna"] is not None:
                svg.append(f'<path d="M{x(r["Sol"]):.2f} {y} H{x(r["Luna"]):.2f}" stroke="currentColor"/>')
            if r["Sol"] is not None: circle(x(r["Sol"]),y)
            if r["Luna"] is not None: triangle(x(r["Luna"]),y)
        label(left,height-10,"0"); label(right,height-10,maximum,"end")
        label((left+right)/2,height-10,"Gold", "middle")
        legend = "Sol: circle. Luna: triangle. Dashed lines: thresholds."
    elif form == "stack":
        cats=spec["categories"]
        block = 60 + 22 * len(cats)
        for i,r in enumerate(rows):
            y=35+i*block; label(left-10,y+5,r["model"],"end"); total=sum(r[k] for k in cats); pos=left
            for j,k in enumerate(cats):
                val=r[k]; w=(right-left)*val/total if total else 0
                if w:
                    pattern = ('none', '5 2', '1 2', '8 2 1 2')[j % 4]
                    svg.append(f'<rect x="{pos:.2f}" y="{y-12}" width="{w:.2f}" height="24" fill="var(--chart-band)" stroke="currentColor" stroke-width="2" stroke-dasharray="{pattern}"/>')
                    # A leader ties every category and count directly to its segment.
                    ly=y+38+j*22
                    svg.append(f'<path d="M{pos+w/2:.2f} {y+12} L{right+8} {ly-5}" fill="none" stroke="currentColor" stroke-width="1"/>')
                    label(right+10,ly,f"{k}: {val}")
                pos+=w
            label(left,y+25,"0%"); label(right,y+25,"100%","end")
        legend="Each segment has a leader to its unit or location and count."
    elif form == "scatter":
        maximum=max([r[k] for r in rows for k in ("first","last") if r[k] is not None]+[30,1]); bottom=height-35; top=25; x=lambda v:left+(right-left)*v/maximum; y=lambda v:bottom-(bottom-top)*v/maximum
        for a in (f'M{x(30):.2f} {top}V{bottom}',f'M{left} {y(30):.2f}H{right}'):
            svg.append(f'<path d="{a}" stroke="currentColor" stroke-dasharray="4 4"/>')
        for r in rows:
            if r["first"] is not None and r["last"] is not None: circle(x(r["first"]),y(r["last"]),r["died"])
        svg.append(f'<path d="M{left} {top}V{bottom}H{right}" fill="none" stroke="currentColor"/>')
        label(left,bottom+20,"0"); label(right,bottom+20,maximum,"end")
        label((left+right)/2,bottom+20,"First hit distance (units)","middle")
        label(left-10,top,maximum,"end"); label(left-10,bottom,"0","end")
        label(left-10,(top+bottom)/2,"Last distance (units)","end")
        legend="Filled circle: died. Open circle: survived. Dashed lines: keep radius of 30."
    else:
        maximum=max([r["ticks"] for r in rows]+[1]); x=lambda v:left+(right-left)*v/maximum
        for i, group in enumerate(("Yes","No")):
            y=50+i*45; label(left-10,y+4,group,"end")
            for r in rows:
                if r["group"]==group:
                    (circle if group=="Yes" else triangle)(x(r["ticks"]),y)
        label(left,height-10,"0"); label(right,height-10,maximum,"end"); label((left+right)/2,height-10,"End tick","middle"); legend="Yes: circle. No: triangle."
    svg.append('</svg>')
    columns = list(rows[0]) if rows else []
    head = ''.join('<th>'+esc(c)+'</th>' for c in columns)
    body = ''.join('<tr>'+''.join('<td>'+esc(r[c])+'</td>' for c in columns)+'</tr>' for r in rows)
    payload=json.dumps(spec,sort_keys=True,separators=(",", ":")).replace("</", "<\\/")
    thresholds = ''.join(f'<tr><td>{esc(value)}</td></tr>' for value in spec.get("thresholds", []))
    threshold_table = f'<table><thead><tr><th>Reference line</th></tr></thead><tbody>{thresholds}</tbody></table>' if thresholds else ''
    return f'<figure class="chart"><figcaption data-chart-label="{esc(ident)}">{esc(spec["title"])}</figcaption><div class="chart-legend" data-chart-label="{esc(ident)}">{esc(legend)}</div>{"".join(svg)}{narrow_reason1_svg(spec)}<script type="application/json" data-chart="{esc(ident)}">{payload}</script><details data-chart-label="{esc(ident)}"><summary>View chart data</summary><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{threshold_table}</details></figure>'


def reason2_specs(data):
    """Recompute the four peace-reason charts from game records."""
    games = data['games']['peace']
    fact = lambda g, m: g['facts']['seats'][g['players'][m]]
    specs = {}
    def add(n, title, columns, rows, **kw):
        ident = 'reason-peace-' + n
        specs[ident] = dict(id=ident, kind='reason-2.' + n, run='peace', reason=n,
                            title=title, columns=columns, rows=rows, **kw)
    rows = [[g['row']['match_id'], model, run, g['measures'][model]['recruit_gold'],
             g['measures'][model]['trade_gold'], sum(g['measures'][model]['recruits'].values())]
            for run in ('v4', 'peace') for g in data['games'][run] for model in ('sol', 'luna')]
    add('1', 'Recruit spending, trade and recruits per game',
        ['Game', 'Model', 'Rule', 'Recruit gold', 'Net trade gold', 'Recruits'], rows)
    rows = [[m, *[sum(fact(g,m)['lost_at'][place] for g in games)
                   for place in ('home', 'field', 'enemy keep')]] for m in ('sol','luna')]
    health = [[g['row']['match_id'], m, fact(g,m)['lord_health_end']]
              for g in games for m in ('sol','luna') if fact(g,m)['lord_health_end'] is not None]
    add('2', 'Where soldiers died and lord health at the end',
        ['Model', 'Home', 'Field', 'Enemy keep'], rows, health=health)
    rows = [[g['row']['match_id'], m, fact(g,m)['first_attack_order'],
             fact(g,m)['arrived_at_enemy_keep'],
             g['row']['ticks'] - fact(g,m)['arrived_at_enemy_keep']
             if fact(g,m)['arrived_at_enemy_keep'] is not None else None]
            for g in games for m in ('sol','luna')]
    add('3', 'First attack, arrival and time remaining',
        ['Game', 'Model', 'First attack', 'Arrival', 'Ticks left'], rows,
        median=data['numbers'].get('v4.arrival_to_kill.median'))
    rows = [[g['row']['match_id'], m, max(0,g['snapshots'][m]['end']['wall_tiles']-25),
             g['measures'][m]['build_orders']['wall'], data['peace_rings'].get((g['row']['match_id'],m))]
            for g in games for m in ('sol','luna')]
    add('4', 'Wall tiles, wall orders and ordered rings',
        ['Game', 'Model', 'Added wall tiles', 'Wall orders', 'Ordered ring'], rows)
    return specs


def render_reason2_chart(spec):
    """Draw the peace-reason data with a matching embedded payload and table."""
    esc = lambda x: html.escape(str(x), quote=True)
    ident, kind, rows = spec['id'], spec['reason'], spec['rows']
    height = max(180, 75 + 25 * (len(rows) + (1 if kind == '3' else 0) if kind in ('3','4') else (len(spec.get('health',[])) if kind == '2' else 4)))
    svg = [f'<svg id="{esc(ident)}" data-variant="wide" viewBox="0 0 850 {height}" role="img" aria-label="{esc(spec["title"])}">']
    def label(x,y,s,anchor='start'):
        svg.append(f'<text data-chart-label="{esc(ident)}" x="{x}" y="{y}" text-anchor="{anchor}" fill="currentColor">{esc(chart_number_text(s))}</text>')
    def marker(x,y,model):
        if model == 'sol':
            svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="var(--chart-main,#004b8d)"/>')
        else:
            svg.append(f'<path d="M{x:.2f} {y-5:.2f}l-5 9h10z" fill="var(--chart-alt,#8b3150)"/>')
    def axis(x,y,w):
        svg.append(f'<path d="M{x} {y-8}v8h{w}" fill="none" stroke="currentColor"/>')
    label(8,18,'Sol: circle; Luna: triangle')
    if kind == '1':
        groups = [('sol','v4'),('luna','v4'),('sol','peace'),('luna','peace')]
        for panel, col in enumerate((3,4,5)):
            x0 = 170+panel*195
            vals = [r[col] for r in rows]; lo=min([0]+vals); hi=max([0]+vals); span=max(1,hi-lo)
            label(x0,38,spec['columns'][col]); axis(x0,155,165)
            label(x0,172,lo); label(x0+165,172,hi,'end')
            for i,(model,run) in enumerate(groups):
                y=55+i*25
                if panel==0: label(8,y+4,model.title()+' '+run)
                for r in rows:
                    if r[1:3] == [model,run]: marker(x0+165*(r[col]-lo)/span,y,model)
    elif kind == '2':
        label(8,38,'Home: solid / Field: dashed / Enemy keep: dotted; counts at right')
        colors=('var(--chart-main,#004b8d)','var(--chart-alt,#8b3150)','var(--chart-third,#4e5b00)')
        for i,r in enumerate(rows):
            y=50+i*26; total=sum(r[1:]); pos=180
            label(8,y+12,r[0].title())
            for j,v in enumerate(r[1:]):
                w=500*v/total if total else 0
                if v:
                    svg.append(f'<rect x="{pos:.2f}" y="{y}" width="{w:.2f}" height="16" fill="{colors[j]}" stroke="currentColor" stroke-dasharray="{["none","4 2","1 2"][j]}"/>')
                if w>30: label(pos+w/2,y+12,str(v),'middle')
                pos+=w
            label(690,y+12,' / '.join(str(v) for v in r[1:]))
        label(8,115,'Lord health at end: one mark per seat-game')
        health=spec['health']; maximum=max([r[2] for r in health if r[2] is not None]+[1])
        axis(180,height-20,500); label(180,height-4,0); label(680,height-4,maximum,'end')
        for i,(match,model,value) in enumerate(health):
            label(8,134+i*12,model.title())
            if value is not None: marker(180+500*value/maximum,130+i*12,model)
    elif kind == '3':
        x0=190; width=500; scale=lambda n:x0+width*n/14400
        svg.append(f'<path d="M{scale(4800):.2f} 30V{height-30}" stroke="currentColor" stroke-dasharray="4 4"/>')
        label(scale(4800),28,'4,800','middle'); label(x0,38,'Attack: circle; arrival: diamond; line: ticks left')
        for i,(match,model,attack,arrival,left) in enumerate(rows):
            y=55+25*i; label(8,y+4,model.title())
            if attack is not None: svg.append(f'<circle cx="{scale(attack):.2f}" cy="{y}" r="4" fill="var(--chart-main,#004b8d)"/>')
            if arrival is not None:
                x=scale(arrival); end=scale(arrival+left)
                svg.append(f'<path d="M{x:.2f} {y}H{end:.2f} M{x:.2f} {y-5}l5 5-5 5-5-5z" stroke="var(--chart-alt,#8b3150)" fill="var(--chart-alt,#8b3150)"/>')
        axis(x0,height-20,width); label(x0,height-4,0); label(x0+width,height-4,'14,400','end')
        median=spec['median']
        if isinstance(median,(int,float)):
            median_y = 55 + 25 * len(rows)
            svg.append(f'<path d="M{x0} {median_y}h{width*median/14400:.2f}" stroke="var(--chart-alt,#8b3150)" stroke-width="3"/>')
            label(8,median_y+4,'v4 median: '+str(median)+' ticks')
    else:
        maxval=max([r[2] for r in rows]+[1]); x0=240; width=310
        label(x0,38,'Added wall tiles'); label(590,38,'Orders / ring')
        for i,(match,model,tiles,orders,ring) in enumerate(rows):
            y=55+25*i; label(8,y+4,model.title()); marker(x0+width*tiles/maxval,y,model)
            label(590,y+4,str(orders)+' / '+('yes' if ring else 'no' if ring is False else 'unknown'))
        axis(x0,height-20,width); label(x0,height-4,0); label(x0+width,height-4,maxval,'end')
    svg.append('</svg>')
    def table(columns, rows):
        head=''.join('<th>'+esc(v)+'</th>' for v in columns)
        body=''.join('<tr>'+''.join('<td>'+esc(v if v is not None else 'Not observed')+'</td>' for v in row)+'</tr>' for row in rows)
        return '<table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table>'
    tables=table(spec['columns'],rows)
    if kind=='2': tables+=table(['Game','Model','Lord health at end'],spec['health'])
    if kind=='3': tables+=table(['v4 median arrival to kill'],[[spec['median']]])
    payload=json.dumps(spec,sort_keys=True,separators=(',',':')).replace('</','<\\/')
    return (f'<figure class="chart"><figcaption>{esc(spec["title"])}</figcaption>'+''.join(svg)+narrow_reason2_svg(spec)+
            f'<script type="application/json" data-chart="{esc(ident)}">{payload}</script>'+
            f'<details data-chart-label="{esc(ident)}"><summary>View chart data</summary>{tables}</details></figure>')


def narrow_reason2_svg(spec):
    """Render a peace reason chart for phones: panels stacked, legends above.

    Args:
        spec: A reason-2 chart spec from ``reason2_specs``.

    Returns:
        The narrow ``<svg>`` element as a string; same marks and values as the wide one.
    """
    ident, kind, rows = spec['id'], spec['reason'], spec['rows']
    out = []
    label = lambda x, y, text, anchor='start': out.append(narrow_label(ident, x, y, text, anchor))
    right = NARROW_WIDTH - 8
    def marker(x, y, model):
        if model == 'sol':
            out.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="5" fill="var(--chart-main,#004b8d)"/>')
        else:
            out.append(f'<path d="M{x:.2f} {y-6:.2f}l-6 11h12z" fill="var(--chart-alt,#8b3150)"/>')
    def axis(x, y, w):
        out.append(f'<path d="M{x} {y-8}v8h{w}" fill="none" stroke="currentColor"/>')
    label(8, 18, 'Sol: circle; Luna: triangle')
    if kind == '1':
        groups = [('sol', 'v4'), ('luna', 'v4'), ('sol', 'peace'), ('luna', 'peace')]
        x0, width, panel_h = 100, right - 100 - 4, 190
        for panel, col in enumerate((3, 4, 5)):
            top = 30 + panel*panel_h
            vals = [r[col] for r in rows]; lo = min([0]+vals); hi = max([0]+vals); span = max(1, hi-lo)
            label(8, top+20, spec['columns'][col])
            for i, (model, run) in enumerate(groups):
                y = top + 45 + i*28
                label(8, y+5, model.title()+' '+run)
                for r in rows:
                    if r[1:3] == [model, run]: marker(x0+width*(r[col]-lo)/span, y, model)
            axis(x0, top+160, width); label(x0, top+178, lo); label(x0+width, top+178, hi, 'end')
        height = 30 + 3*panel_h
    elif kind == '2':
        label(8, 40, 'Home: solid. Field: dashed.')
        label(8, 60, 'Enemy keep: dotted. Counts at right.')
        colors = ('var(--chart-main,#004b8d)', 'var(--chart-alt,#8b3150)', 'var(--chart-third,#4e5b00)')
        left = 8
        for i, r in enumerate(rows):
            y = 90 + i*56; total = sum(r[1:]); pos = left
            label(left, y, r[0].title()); label(right, y, ' / '.join(str(v) for v in r[1:]), 'end')
            for j, v in enumerate(r[1:]):
                w = (right-left)*v/total if total else 0
                if v:
                    out.append(f'<rect x="{pos:.2f}" y="{y+8}" width="{w:.2f}" height="20" fill="{colors[j]}" stroke="currentColor" stroke-dasharray="{["none","4 2","1 2"][j]}"/>')
                if w > 30:  # In-bar count in the page colour, readable on the filled bar.
                    out.append(narrow_label(ident, pos+w/2, y+24, str(v), 'middle').replace('fill="currentColor"', 'fill="var(--page, #fff)"'))
                pos += w
        top = 90 + len(rows)*56
        label(8, top, 'Lord health at end: one mark per seat-game')
        health = spec['health']; maximum = max([r[2] for r in health if r[2] is not None]+[1])
        x0 = 64; width = right - x0
        for i, (match, model, value) in enumerate(health):
            y = top + 24 + i*22
            label(8, y+5, model.title())
            if value is not None: marker(x0+width*value/maximum, y, model)
        base = top + 24 + len(health)*22
        axis(x0, base, width); label(x0, base+18, 0); label(x0+width, base+18, maximum, 'end')
        height = base + 26
    elif kind == '3':
        x0 = 56; width = right - x0; scale = lambda n: x0+width*n/14400
        label(8, 40, 'Attack: circle; arrival: diamond;')
        label(8, 60, 'line: ticks left.')
        top = 100
        median = spec['median']
        median_rows = 2 if isinstance(median, (int, float)) else 0
        bottom = top + 26*len(rows) + 26*median_rows
        out.append(f'<path d="M{scale(4800):.2f} {top-16}V{top + 26*len(rows) - 13}" stroke="currentColor" stroke-dasharray="4 4"/>')
        label(scale(4800), top-20, '4,800', 'middle')
        for i, (match, model, attack, arrival, left) in enumerate(rows):
            y = top + 26*i; label(8, y+5, model.title())
            if attack is not None: out.append(f'<circle cx="{scale(attack):.2f}" cy="{y}" r="5" fill="var(--chart-main,#004b8d)"/>')
            if arrival is not None:
                x = scale(arrival); end = scale(arrival+left)
                out.append(f'<path d="M{x:.2f} {y}H{end:.2f} M{x:.2f} {y-6}l6 6-6 6-6-6z" stroke="var(--chart-alt,#8b3150)" fill="var(--chart-alt,#8b3150)"/>')
        if median_rows:
            # The median gets its own label line so the label never covers the bar.
            median_y = top + 26*len(rows)
            label(8, median_y+5, 'v4 median: '+str(median)+' ticks')
            out.append(f'<path d="M{x0} {median_y+26}h{width*median/14400:.2f}" stroke="var(--chart-alt,#8b3150)" stroke-width="3"/>')
        axis(x0, bottom+16, width); label(x0, bottom+34, 0); label(x0+width, bottom+34, '14,400', 'end')
        height = bottom + 42
    else:
        maxval = max([r[2] for r in rows]+[1]); x0 = 64; width = 160
        label(x0, 48, 'Added wall tiles'); label(right, 48, 'Orders / ring', 'end')
        for i, (match, model, tiles, orders, ring) in enumerate(rows):
            y = 76 + 26*i; label(8, y+5, model.title()); marker(x0+width*tiles/maxval, y, model)
            label(right, y+5, str(orders)+' / '+('yes' if ring else 'no' if ring is False else 'unknown'), 'end')
        base = 76 + 26*len(rows)
        axis(x0, base, width); label(x0, base+18, 0); label(x0+width, base+18, maxval, 'end')
        height = base + 26
    return narrow_svg(ident, height, spec['title'], out)


def other_chart_specs(data):
    """Compute timing, order mix and loss maps from the verified source games."""
    specs = {}
    for run, games in data["games"].items():
        for model in ("sol", "luna"):
            rows = []
            for event in ("economy", "military", "defence", "recruit", "attack"):
                ticks = []
                for game in games:
                    orders = game["facts"]["orders"][game["players"][model]]
                    def matches(order):
                        if not order["ok"]:
                            return False
                        if event in ("economy", "military", "defence"):
                            return order["cmd"] == "build" and behaviour.CATEGORIES.get(order["args"].get("building")) == event
                        return order["cmd"] == event
                    found = [o["tick"] for o in orders if matches(o)]
                    if found:
                        ticks.append(min(found))
                rows.append({"event": event, "count": len(ticks), "min": min(ticks) if ticks else None,
                             "median": statistics.median(ticks) if ticks else None, "max": max(ticks) if ticks else None})
            ident = f"timing-{run}-{model}"
            specs[ident] = {"id": ident, "kind": "timing", "run": run, "model": model, "rows": rows}
            commands = sorted({o["cmd"] for g in games for o in g["facts"]["orders"][g["players"][model]]})
            rows = []
            for cmd in commands:
                orders = [o for g in games for o in g["facts"]["orders"][g["players"][model]] if o["cmd"] == cmd]
                accepted = sum(o["ok"] for o in orders)
                rows.append({"command": cmd, "accepted": accepted, "refused": len(orders)-accepted,
                             "games": len(games), "mean": accepted / len(games) if games else 0,
                             "refused_share": (len(orders)-accepted) / len(orders) if orders else 0})
            ident = f"order-mix-{run}-{model}"
            specs[ident] = {"id": ident, "kind": "orders", "run": run, "model": model, "rows": rows}
        for seat in (1, 2):
            selected = [g for g in games if g["players"]["sol"] == seat]
            if not selected:
                continue
            game = selected[0]
            grid = game["tel"]["grid"]
            if isinstance(grid, list):
                grid = {"w": len(grid[0]) if grid else 0, "h": len(grid), "rows": grid}
            marks = [{"match": g["row"]["match_id"], "tick": t, "model": "sol" if owner == seat else "luna", "x": u, "y": v, "place": place}
                     for g in selected for t, owner, u, v, place in g["facts"]["deaths"]]
            keeps = [{"model": model, "x": game["facts"]["keeps"][game["players"][model]][0],
                      "y": game["facts"]["keeps"][game["players"][model]][1]} for model in ("sol", "luna")]
            ident = f"loss-map-{run}-seat-{seat}"
            specs[ident] = {"id": ident, "kind": "map", "run": run, "seat": seat,
                            "width": grid["w"], "height": grid["h"], "terrain": grid["rows"], "keeps": keeps, "marks": marks}
    return specs


def render_other_chart(spec):
    """Render the chart and its complete source-derived data table."""
    ident = spec["id"]
    esc = lambda x: html.escape(str(x), quote=True)
    tag = f'data-chart-label="{esc(ident)}"'
    svg = []
    table = []
    if spec["kind"] == "timing":
        svg.append('<svg id="%s" data-variant="wide" viewBox="0 0 720 230" role="img" aria-label="First order timing">' % esc(ident))
        svg.append('<path d="M150 10V180H700" fill="none" stroke="currentColor"/>')
        for i, row in enumerate(spec["rows"]):
            y = 25 + i * 30
            svg.append(f'<text x="145" y="{y+4}" text-anchor="end" fill="currentColor">{esc(row["event"])}</text>')
            if row["count"]:
                x = lambda t: 150 + 550 * t / 14400
                svg.append(f'<path d="M{x(row["min"]):.2f} {y}H{x(row["max"]):.2f}" stroke="var(--chart-main, #004b8d)" stroke-width="3"/><circle cx="{x(row["median"]):.2f}" cy="{y}" r="5" fill="var(--chart-main, #004b8d)"/>')
            else:
                svg.append(f'<text {tag} x="155" y="{y+4}" fill="currentColor">none</text>')
            svg.append(f'<text {tag} x="695" y="{y+4}" text-anchor="end" fill="currentColor">{row["count"]}</text>')
            table.append(f'<tr><td>{esc(row["event"])}</td><td>{row["count"]}</td><td>{esc(row["min"])}</td><td>{esc(row["median"])}</td><td>{esc(row["max"])}</td></tr>')
        for t in (0,4800,9600,14400):
            anchor = 'start' if t == 0 else 'end' if t == 14400 else 'middle'
            svg.append(f'<text {tag} x="{150+550*t/14400:.2f}" y="200" text-anchor="{anchor}" fill="currentColor">{t:,}</text>')
        caption = f'{spec["model"].title()} first accepted orders in {spec["run"]}. Dot: median. Bar: range. Number: games with an event.'
        headers = ('Event','Games','Minimum tick','Median tick','Maximum tick')
    elif spec["kind"] == "orders":
        height = max(100, 55 + 30 * len(spec["rows"]))
        label_width = max(150, 12 * max((len(r["command"]) for r in spec["rows"]), default=0) + 10)
        svg.append(f'<svg id="{esc(ident)}" data-variant="wide" viewBox="0 0 {label_width + 570} {height}" role="img" aria-label="Accepted orders per game and refused share">')
        maxval = max([r["mean"] for r in spec["rows"]]+[1])
        for i,row in enumerate(spec["rows"]):
            y = 25 + i*30
            total = row["accepted"] + row["refused"]
            percent = (row["refused"] * 200 + total) // (2 * total) if total else 0
            mean = f'{row["mean"]:,.2f}'.rstrip('0').rstrip('.')
            svg.append(f'<text x="{label_width-5}" y="{y+4}" text-anchor="end" fill="currentColor">{esc(row["command"])}</text><rect x="{label_width}" y="{y-8}" width="{350*row["mean"]/maxval:.2f}" height="16" fill="var(--chart-main, #004b8d)"/><text {tag} x="{label_width+360}" y="{y+4}" fill="currentColor">{mean}; {percent}% refused</text>')
            table.append(f'<tr><td>{esc(row["command"])}</td><td>{row["accepted"]}</td><td>{row["refused"]}</td><td>{row["games"]}</td><td>{row["mean"]}</td><td>{row["refused_share"]}</td></tr>')
        svg.append(f'<path d="M{label_width} 10V{height-20}H{label_width+450}" fill="none" stroke="currentColor"/>')
        caption = f'{spec["model"].title()} orders in {spec["run"]}. Bars show accepted orders per game; labels show that average and the percentage refused. An accepted order was allowed by the game; a refused order was rejected.'
        headers = ('Command','Accepted','Refused','Games','Accepted per game','Refused share')
    else:
        w,h = spec['width'],spec['height']
        svg.append(f'<svg id="{esc(ident)}" data-variant="wide" viewBox="-100 -40 {w+200} {h+80}" role="img" aria-label="Soldier losses on map">')
        svg.append(f'<rect width="{w}" height="{h}" fill="var(--chart-band, #999)" fill-opacity=".2"/>')
        terrain_codes = sorted(set(''.join(spec['terrain'])) - {' ', '.'})
        terrain_fills = ('#a7bf8c', '#8aa6ae', '#c3a47c', '#99928b', '#718a72', '#b7ab89')
        for i, code in enumerate(terrain_codes):
            table.append(f'<tr><td>Terrain code</td><td>{esc(code)}</td><td>Fill</td><td>{terrain_fills[i % len(terrain_fills)]}</td><td></td><td></td></tr>')
        for y, row in enumerate(spec['terrain']):
            start = 0
            while start < len(row):
                end = start + 1
                while end < len(row) and row[end] == row[start]:
                    end += 1
                if row[start] in terrain_codes:
                    fill = terrain_fills[terrain_codes.index(row[start]) % len(terrain_fills)]
                    svg.append(f'<rect x="{start}" y="{y}" width="{end-start}" height="1" fill="{fill}"/>')
                start = end
            table.append(f'<tr><td>Terrain row</td><td>{y}</td><td>{esc(row)}</td><td></td><td></td><td></td></tr>')
        for keep in spec['keeps']:
            x,y=keep['x'],keep['y']
            table.append(f'<tr><td>Keep</td><td></td><td>{esc(keep["model"])}</td><td>{x}</td><td>{y}</td><td>Radius 30</td></tr>')
            anchor = 'start' if x < w / 2 else 'end'
            label_x = x + 32 if anchor == 'start' else x - 32
            svg.append(f'<circle cx="{x}" cy="{y}" r="30" fill="none" stroke="currentColor" stroke-dasharray="3 2"/><text x="{label_x}" y="{y}" text-anchor="{anchor}" fill="currentColor">{esc(keep["model"].title())} keep</text>')
        for mark in spec['marks']:
            x,y=mark['x'],mark['y']
            if mark['model']=='sol': svg.append(f'<circle cx="{x}" cy="{y}" r="2" fill="var(--chart-main, #004b8d)"/>')
            else: svg.append(f'<path d="M{x} {y-3}l-3 6h6Z" fill="var(--chart-alt, #922b21)"/>')
            table.append(f'<tr><td>{esc(mark["match"])}</td><td>{mark["tick"]}</td><td>{esc(mark["model"])}</td><td>{x}</td><td>{y}</td><td>{esc(mark["place"])}</td></tr>')
        caption = f'{spec["run"]}: Sol in seat {spec["seat"]}. Each mark is a lost soldier at its last position. Circles: Sol. Triangles: Luna. Dashed circles show the 30-tile keep radius. Flat colours show terrain codes, not elevation; the data table maps codes to colours. Marks: {len(spec["marks"])}.'
        headers = ('Game','Tick','Model','X','Y','Place')
    svg.append('</svg>')
    payload=json.dumps(spec,sort_keys=True,separators=(',', ':')).replace('</','<\\/')
    return (f'<figure class="chart" {tag}><figcaption>{esc(caption)}</figcaption>'+''.join(svg)+narrow_other_svg(spec)+
            f'<script type="application/json" data-chart="{esc(ident)}">{payload}</script><details {tag}><summary>View chart data</summary><table><thead><tr>'+''.join(f'<th>{esc(h)}</th>' for h in headers)+'</tr></thead><tbody>'+''.join(table)+'</tbody></table></details></figure>')


def narrow_other_svg(spec):
    """Render a timing, order-mix or loss-map chart for phones.

    Timing and order rows put their label and number on a line above the bar.
    The map keeps map coordinates (it is about 400 units wide), puts keep labels
    above their circles in larger text and draws marks slightly larger.

    Args:
        spec: A spec of kind ``timing``, ``orders`` or ``map`` from ``other_chart_specs``.

    Returns:
        The narrow ``<svg>`` element as a string; same marks and values as the wide one.
    """
    ident = spec['id']
    out = []
    label = lambda x, y, text, anchor='start': out.append(narrow_label(ident, x, y, text, anchor))
    left, right = 8, NARROW_WIDTH - 8
    if spec['kind'] == 'timing':
        x = lambda t: left + (right-left) * t / 14400
        for i, row in enumerate(spec['rows']):
            y = 22 + i*44
            label(left, y, row['event']); label(right, y, row['count'], 'end')
            if row['count']:
                out.append(f'<path d="M{x(row["min"]):.2f} {y+16}H{x(row["max"]):.2f}" stroke="var(--chart-main, #004b8d)" stroke-width="3"/><circle cx="{x(row["median"]):.2f}" cy="{y+16}" r="5" fill="var(--chart-main, #004b8d)"/>')
            else:
                label(left, y+21, 'none')
        base = 22 + len(spec['rows'])*44
        out.append(f'<path d="M{left} {base-8}H{right}" fill="none" stroke="currentColor"/>')
        for t, anchor in ((0, 'start'), (7200, 'middle'), (14400, 'end')):
            label(x(t), base+12, f'{t:,}', anchor)
        return narrow_svg(ident, base + 20, 'First order timing', out)
    if spec['kind'] == 'orders':
        maxval = max([r['mean'] for r in spec['rows']]+[1])
        for i, row in enumerate(spec['rows']):
            y = 22 + i*44
            total = row['accepted'] + row['refused']
            percent = (row['refused'] * 200 + total) // (2 * total) if total else 0
            mean = f'{row["mean"]:,.2f}'.rstrip('0').rstrip('.')
            label(left, y, row['command']); label(right, y, f'{mean}; {percent}% refused', 'end')
            out.append(f'<rect x="{left}" y="{y+6}" width="{(right-left)*row["mean"]/maxval:.2f}" height="14" fill="var(--chart-main, #004b8d)"/>')
        base = 22 + len(spec['rows'])*44
        out.append(f'<path d="M{left} {base-18}H{right}" fill="none" stroke="currentColor"/>')
        return narrow_svg(ident, base - 10, 'Accepted orders per game and refused share', out)
    w, h = spec['width'], spec['height']
    out.append(f'<rect width="{w}" height="{h}" fill="var(--chart-band, #999)" fill-opacity=".2"/>')
    terrain_codes = sorted(set(''.join(spec['terrain'])) - {' ', '.'})
    terrain_fills = ('#a7bf8c', '#8aa6ae', '#c3a47c', '#99928b', '#718a72', '#b7ab89')
    for y, row in enumerate(spec['terrain']):
        start = 0
        while start < len(row):
            end = start + 1
            while end < len(row) and row[end] == row[start]:
                end += 1
            if row[start] in terrain_codes:
                fill = terrain_fills[terrain_codes.index(row[start]) % len(terrain_fills)]
                out.append(f'<rect x="{start}" y="{y}" width="{end-start}" height="1" fill="{fill}"/>')
            start = end
    for mark in spec['marks']:
        x, y = mark['x'], mark['y']
        if mark['model'] == 'sol': out.append(f'<circle cx="{x}" cy="{y}" r="3" fill="var(--chart-main, #004b8d)"/>')
        else: out.append(f'<path d="M{x} {y-4}l-4 8h8Z" fill="var(--chart-alt, #922b21)"/>')
    # The viewBox is the map itself unless a mark, keep circle or label reaches past it.
    xs = [0, w] + [m['x'] + d for m in spec['marks'] for d in (-4, 4)]
    ys = [0, h] + [m['y'] + d for m in spec['marks'] for d in (-4, 4)]
    labels = []
    for keep in spec['keeps']:
        x, y = keep['x'], keep['y']
        text = keep['model'].title() + ' keep'
        out.append(f'<circle cx="{x}" cy="{y}" r="30" fill="none" stroke="currentColor" stroke-dasharray="3 2"/>')
        # Label above the circle (below it near the top edge), kept inside the map when it fits.
        half = len(text) * 5  # 18-unit text is about 10 units per character.
        label_x = min(max(x, half), w - half) if w >= 2 * half else x
        label_y = y - 36 if y - 36 > 20 else y + 50
        xs += [x - 30, x + 30, label_x - half, label_x + half]
        ys += [y - 30, y + 30, label_y - 18, label_y + 5]
        labels.append(narrow_label(ident, label_x, label_y, text, 'middle').replace(
            '<text ', '<text font-size="18" font-weight="600" stroke="var(--page, #fff)" stroke-width="4" paint-order="stroke" ', 1))
    out += labels
    viewbox = f'{min(xs):g} {min(ys):g} {max(xs) - min(xs):g} {max(ys) - min(ys):g}'
    return narrow_svg(ident, None, 'Soldier losses on map', out, viewbox=viewbox)


def chart_specs(data):
    """Return source-derived over-time chart data, without extrapolating after game end."""
    specs = {}
    for run, games in data["games"].items():
        for model in ("sol", "luna"):
            for metric in ("gold", "army", "population"):
                grid = list(range(0, 14401, 200))
                series = []
                for game in games:
                    seat = game["players"][model]
                    if metric == "army":
                        source = list(zip(game["facts"]["series"]["ticks"], game["facts"]["series"]["soldiers"][seat]))
                    else:
                        source = [(tick, values[str(seat)][metric]) for tick, values in game["tel"]["economy"]]
                    end = game["row"]["ticks"]
                    points = []
                    index = -1
                    for tick in grid:
                        while index + 1 < len(source) and source[index + 1][0] <= tick:
                            index += 1
                        if tick <= end and index >= 0:
                            points.append([tick, source[index][1]])
                    while index + 1 < len(source) and source[index + 1][0] <= end:
                        index += 1
                    if end % 200 and index >= 0:
                        points.append([end, source[index][1]])
                    series.append({"match": game["row"]["match_id"], "end": end, "points": points})
                summaries = []
                for tick in grid:
                    running = sum(game["end"] >= tick for game in series)
                    values = [point[1] for game in series for point in game["points"] if point[0] == tick]
                    if running * 2 >= len(games) and values:
                        summaries.append([tick, running, min(values), statistics.median(values), max(values)])
                    else:
                        summaries.append([tick, running, None, None, None])
                ident = f"time-{run}-{model}-{metric}"
                specs[ident] = {"id": ident, "kind": "time", "run": run, "model": model,
                                "metric": metric, "series": series, "summary": summaries}
    specs.update(reason1_specs(data))
    specs.update(reason2_specs(data))
    specs.update(other_chart_specs(data))
    return specs


def time_svg(spec, narrow=False):
    """Draw an over-time chart: game lines, median, range band and running-games strip.

    Args:
        spec: A ``time`` chart spec from ``chart_specs``.
        narrow: True for the phone variant (360 units wide, three axis ticks).

    Returns:
        The ``<svg>`` element as a string.
    """
    ident = spec["id"]
    esc = lambda value: html.escape(str(value), quote=True)
    if narrow:
        variant, tag = 'narrow', f' data-chart-label="{esc(ident)}"'
        width, height, left, top, plot_w, plot_h = NARROW_WIDTH, 325, 56, 25, 294, 200
        ticks = ((0, "0", "start"), (7200, "7,200", "middle"), (14400, "14,400", "end"))
    else:
        variant, tag = 'wide', ''
        width, height, left, top, plot_w, plot_h = 720, 350, 55, 25, 640, 225
        ticks = ((0, "0", "middle"), (4800, "4,800", "middle"), (9600, "9,600", "middle"), (14400, "14,400", "middle"))
    values = [p[1] for series in spec["series"] for p in series["points"]]
    ymin, ymax = min(values + [0]), max(values + [1])
    x = lambda tick: left + plot_w * tick / 14400
    y = lambda value: top + plot_h * (ymax - value) / (ymax - ymin)
    path = lambda points: " ".join(f"{x(t):.2f},{y(v):.2f}" for t, v in points)
    svg = [f'<svg id="{esc(ident)}{"-narrow" if narrow else ""}" data-variant="{variant}" viewBox="0 0 {width} {height}" role="img" aria-label="{esc(spec["model"].title() + " " + spec["metric"] + " over time")}">',
           f'<path d="M{left} {top}V{top+plot_h}H{left+plot_w}" fill="none" stroke="currentColor"/>']
    for series in spec["series"]:
        if series["points"]:
            svg.append(f'<polyline points="{path(series["points"])}" fill="none" stroke="var(--chart-muted, #666)" stroke-opacity=".55" stroke-width="1" stroke-dasharray="3 4"/>')
    segments = []
    for row in spec["summary"]:
        if row[2] is None:
            if segments and segments[-1]: segments.append([])
        else:
            if not segments: segments.append([])
            segments[-1].append(row)
    for segment in segments:
        if not segment: continue
        upper = [(row[0], row[4]) for row in segment]
        lower = [(row[0], row[2]) for row in reversed(segment)]
        svg.append(f'<polygon points="{path(upper+lower)}" fill="var(--chart-band, #999)" fill-opacity=".25"/>')
        svg.append(f'<polyline points="{path([(row[0], row[3]) for row in segment])}" fill="none" stroke="var(--chart-main, #004b8d)" stroke-width="3"/>')
    for tick, label, anchor in ticks:
        svg.append(f'<text data-chart-label="{esc(ident)}" x="{x(tick):.2f}" y="{top+plot_h+20}" text-anchor="{anchor}" fill="currentColor">{label}</text>')
    svg.append(f'<text data-chart-label="{esc(ident)}" x="{left-5}" y="{top+5}" text-anchor="end" fill="currentColor">{chart_number_text(ymax)}</text>')
    svg.append(f'<text data-chart-label="{esc(ident)}" x="{left-5}" y="{top+plot_h}" text-anchor="end" fill="currentColor">{chart_number_text(ymin)}</text>')
    svg.append(f'<text{tag} x="{left+plot_w/2:.2f}" y="{height-50}" text-anchor="middle" fill="currentColor">Game tick</text>')
    last_label_right = float('-inf')
    previous_count = None
    max_count = max((row[1] for row in spec["summary"]), default=1) or 1
    for tick, count, _, _, _ in spec["summary"]:
        strip_x = x(tick)
        bar_height = 12 * count / max_count
        svg.append(f'<rect x="{strip_x - 1:.2f}" y="{height - 2 - bar_height:.2f}" width="2" height="{bar_height:.2f}" fill="var(--chart-main, #004b8d)"><title>{count} games at tick {tick}</title></rect>')
        label_width = len(str(count)) * 8
        if count != previous_count and strip_x - label_width / 2 >= last_label_right + 8:
            svg.append(f'<text data-chart-label="{esc(ident)}" x="{strip_x:.2f}" y="{height-17}" text-anchor="middle" fill="currentColor">{count}</text>')
            last_label_right = strip_x + label_width / 2
        previous_count = count
    svg.append('</svg>')
    return ''.join(svg)


def render_chart(spec):
    """Render one recomputed spec as an SVG, JSON block and data tables."""
    if spec["kind"].startswith("reason-1."):
        return render_reason1_chart(spec)
    if spec["kind"].startswith("reason-2."):
        return render_reason2_chart(spec)
    if spec["kind"] in ("timing", "orders", "map"):
        return render_other_chart(spec)
    ident = spec["id"]
    esc = lambda value: html.escape(str(value), quote=True)
    svg = time_svg(spec) + time_svg(spec, narrow=True)
    rows = []
    for game in spec["series"]:
        rows.extend(f'<tr><td>{esc(game["match"])}</td><td>{t}</td><td>{esc(v)}</td></tr>' for t, v in game["points"])
    summary = ''.join(f'<tr><td>{t}</td><td>{n}</td><td>{esc(lo)}</td><td>{esc(med)}</td><td>{esc(hi)}</td></tr>' for t,n,lo,med,hi in spec["summary"])
    payload = json.dumps(spec, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return (f'<figure class="chart"><figcaption>{esc(spec["model"].title())}: {esc(spec["metric"])} in {esc(spec["run"])}. '
            'Each thin line is a game; the thick line is the median and the shaded band shows the range. '
            'The strip under the tick axis shows games still running at every sampled tick; labels show spaced count changes. The table lists every count.' +
            (' Late in v4 only the longer games remain.' if spec['run'] == 'v4' else '') + '</figcaption>' + svg +
            f'<script type="application/json" data-chart="{esc(ident)}">{payload}</script>' +
            f'<details data-chart-label="{esc(ident)}"><summary>View chart data</summary><table><thead><tr><th>Game</th><th>Tick</th><th>Value</th></tr></thead><tbody>{"".join(rows)}</tbody></table>' +
            f'<table><thead><tr><th>Tick</th><th>Games</th><th>Minimum</th><th>Median</th><th>Maximum</th></tr></thead><tbody>{summary}</tbody></table></details></figure>')


def turn_numbers(data):
    """Recompute turn intervals and per-tool call counts from all trace records."""
    result = {"turn.limit.orders": 12, "turn.limit.ticks": 200, "turn.limit.alert_ticks": 25}
    for run, games in data['games'].items():
        for model in ('sol', 'luna'):
            gaps, calls, consecutive_gaps = [], {}, []
            for game in games:
                seat = game['players'][model]
                turns = sorted((t for t in game['states'] if t.get('player') == seat), key=lambda t: t.get('turn', 0))
                ticks = [t.get('saw', {}).get('state', {}).get('tick') for t in turns]
                gaps.extend(b-a for a,b in zip(ticks, ticks[1:]) if isinstance(a, (int,float)) and isinstance(b, (int,float)) and b >= a)
                consecutive_gaps.extend(b-a for left, right, a, b in zip(turns, turns[1:], ticks, ticks[1:])
                                        if isinstance(left.get('turn'), int) and right.get('turn') == left['turn'] + 1
                                        and isinstance(a, (int, float)) and isinstance(b, (int, float)) and b >= a)
                for turn in turns:
                    for message in turn.get('exchange', []):
                        for call in message.get('tool_calls', []):
                            name = call.get('function', {}).get('name', 'unknown')
                            calls[name] = calls.get(name, 0) + 1
            prefix = f'turn.{run}.{model}'
            for suffix, value in (('median', statistics.median(gaps) if gaps else 'not observed'), ('min', min(gaps) if gaps else 'not observed'), ('max', max(gaps) if gaps else 'not observed')):
                result[f'{prefix}.{suffix}'] = value
            if run == 'v4' and model == 'luna':
                count_25 = sum(gap == 25 for gap in consecutive_gaps)
                result[prefix + '.gap25.count'] = count_25
                result[prefix + '.gap25.total'] = len(consecutive_gaps)
                result[prefix + '.gap25.percent'] = 100 * count_25 / len(consecutive_gaps) if consecutive_gaps else 'not observed'
            for name, count in calls.items():
                result[f'{prefix}.tool.{name}'] = count
            result.setdefault(f'{prefix}.tool.end_turn', 0)
    return result


def selected_attack_turn(data):
    """Find the trace call matching the first accepted signed attack command."""
    game = next((g for g in data['games']['v4'] if g['row']['match_id'] == data['picks']['v4']), None)
    if not game:
        return None, None
    seat = game['players']['sol']
    attacks = [e for e in game['entries'] if e.get('kind') == 'command' and e.get('player') == seat and e.get('cmd') == 'attack' and e.get('result', {}).get('ok') is True]
    if not attacks:
        return game, None
    first = min(attacks, key=lambda e: e['tick'])
    for turn in game['states']:
        if turn.get('player') != seat or turn.get('turn') != first.get('slice'):
            continue
        messages = turn.get('exchange', [])
        for i, message in enumerate(messages):
            if message.get('role') != 'assistant':
                continue
            end = next((j for j in range(i + 1, len(messages))
                        if messages[j].get('role') == 'assistant'), len(messages))
            for call in message.get('tool_calls', []):
                function = call.get('function', {})
                try:
                    args = json.loads(function.get('arguments', '{}'))
                except (ValueError, TypeError):
                    continue
                if function.get('name') != 'attack' or args != first.get('args'):
                    continue
                results = [m for m in messages[i + 1:end] if m.get('role') == 'tool'
                           and m.get('tool_call_id') == call.get('id')]
                try:
                    result = json.loads(results[0].get('content', '')) if len(results) == 1 else None
                except (ValueError, TypeError):
                    result = None
                if isinstance(result, dict) and result.get('queued') is True:
                    return game, turn
    return game, None


def turn_section(data):
    """Render the turn loop and every source piece of the chosen trace turn."""
    esc = html.escape
    numbers = turn_numbers(data)
    def number(key):
        value = numbers[key]
        return f'<span data-n="{esc(key, quote=True)}" title="{esc(str(value), quote=True)}">{esc(display_number(value, key))}</span>'
    rows = []
    for run in ('v4', 'peace'):
        for model in ('sol', 'luna'):
            prefix = f'turn.{run}.{model}'
            tools = [key for key in sorted(numbers) if key.startswith(prefix + '.tool.')]
            gloss = {'state': 'read the current state', 'look': 'inspect an area',
                     'events': 'read recent events', 'ascii_map': 'read a text map',
                     'select': 'select units', 'commands': 'list available commands',
                     'find_sites': 'find building sites', 'building_info': 'inspect a building',
                     'report': 'read a report', 'end_turn': 'finish the turn',
                     'build': 'construct a building', 'build_wall': 'construct walls',
                     'recruit': 'recruit units', 'move': 'move units', 'attack': 'attack units',
                     'attack_building': 'attack a building', 'attack_ground': 'attack a location',
                     'trade': 'buy or sell goods', 'set_tax': 'change tax',
                     'set_rations': 'change rations', 'set_stance': 'change unit stance',
                     'set_food_allowed': 'change allowed food', 'set_workshop_product': 'change workshop production',
                     'build_siege': 'construct a siege engine', 'buy_ammo': 'buy ammunition'}
            def tool_line(key):
                name = key.split('.tool.', 1)[1]
                description = gloss.get(name, name.replace('_', ' '))
                return '<div>' + esc(name) + ' — ' + esc(description) + ': ' + number(key) + '</div>'
            tool_text = ''.join(tool_line(key) for key in tools) or 'none'
            rows.append(f'<tr><th>{esc(run)} {esc(model.title())}</th><td>{number(prefix + ".median")} ({number(prefix + ".min")} to {number(prefix + ".max")})</td><td>{tool_text}</td></tr>')
    game, turn = selected_attack_turn(data)
    shown = '<p>The first accepted attack turn was not observed in the trace.</p>'
    if turn:
        state = turn.get('saw', {}).get('state', {})
        fields = {key: state.get(key) for key in ('tick', 'gold', 'population', 'popularity')}
        fields['own_unit_count'] = sum(group['count'] for group in state.get('my_units', {}).values())
        fields['enemy_units_in_view'] = state.get('enemy_units_total', len(state.get('enemy_units', [])))
        excerpts = [('State seen', json.dumps(fields, ensure_ascii=False, sort_keys=True), False)]
        for message in turn.get('exchange', []):
            for call in message.get('tool_calls', []):
                function = call.get('function', {})
                excerpts.append(('Tool call', str(function.get('name', '')) + ' ' + str(function.get('arguments', '')), False))
            if message.get('role') == 'tool':
                excerpts.append(('Tool result', str(message.get('content', '')), True))
        excerpts.append(('Note', str(turn.get('note') or ''), False))
        shown = f'<div data-turn-match="{esc(game["row"]["match_id"], quote=True)}" data-turn-player="{esc(str(turn.get("player")), quote=True)}" data-turn-number="{esc(str(turn.get("turn")), quote=True)}">'
        shown += f'<h3 data-turn-heading>Example turn {esc(str(turn.get("turn")))} at tick {esc(display_number(state.get("tick")))} — {esc(str(turn.get("model")))}, player {esc(str(turn.get("player")))}, match {esc(game["row"]["match_id"])}</h3>'
        for index, (label, value, is_result) in enumerate(excerpts):
            body = f'<pre data-turn-piece="{index}">{esc(value)}</pre>'
            shown += f'<h3>{esc(label)}</h3>' + (f'<details><summary>Show full result</summary>{body}</details>' if is_result and len(value) > 600 else body)
        shown += '</div>'
    return ('<section data-section="turn"><h2>How an agent plays a turn</h2>'
        '<div class="turn-loop" role="img" aria-label="The game pauses, models read the state, call tools and queue orders, both end their turn, then the game runs.">'
        '<span>Game pauses</span> → <span>Models see the state</span> → <span>Read tools and queue orders</span> → <span>Both end their turn</span> → <span>Game runs</span> → <span>Game pauses again</span></div>'
        f'<p>Each model gets a summary of the state. Read tools inspect the game; order tools queue actions to execute when play resumes. Each player can queue at most {number("turn.limit.orders")} orders and calls end_turn when finished. The game then runs for up to {number("turn.limit.ticks")} ticks; an alert can stop it early, after at least {number("turn.limit.alert_ticks")} ticks. The gap between turns is this elapsed game time, not time spent thinking.</p>'
        '<p>Tool names in the table are calls made by each model. Their counts include reads and orders; a queued order is not necessarily successfully executed.</p>'
        f'<p>Recorded end_turn calls in v4: Sol {number("turn.v4.sol.tool.end_turn")}, Luna {number("turn.v4.luna.tool.end_turn")}. In peace: Sol {number("turn.peace.sol.tool.end_turn")}, Luna {number("turn.peace.luna.tool.end_turn")}.</p>'
        f'<p>In v4, Luna had {number("turn.v4.luna.gap25.count")} observed consecutive-turn gaps of exactly {number("turn.limit.alert_ticks")} ticks out of {number("turn.v4.luna.gap25.total")} gaps (percentage: {number("turn.v4.luna.gap25.percent")}).</p>'
        '<table data-turn-summary><thead><tr><th>Rule and model</th><th>Ticks between turns: median (range)</th><th>Tools called and counts</th></tr></thead><tbody>'
        + ''.join(rows) + '</tbody></table>' + shown + '</section>')


def reason_verdict(data, run, ident):
    """Apply the declared falsifier, evidence objections, and weakness tests."""
    status = data['status'][(run, ident)]
    n = data['all_numbers']
    tests = {
        ('v4', '1'): 'It fails if Luna matches recruitment spending or peak army in most games; fewer than fifteen larger Sol peaks makes it partial.',
        ('v4', '2'): 'It fails if Luna arrives as often as Sol, or Sol’s home-loss share matches Luna’s. It is partial if fewer than half of Sol’s losses were at the enemy keep.',
        ('v4', '3'): 'It fails if most Luna lord deaths were within the keep radius; fewer than three quarters beyond it makes it partial.',
        ('v4', '4'): 'It fails if recruit mixes overlap by more than half; the horse-archer comparison can make it partial.',
        ('peace', '1'): 'It fails if any model’s median recruitment or trade gold is unchanged from v4. The recruitment comparison provides context for the spending claim.',
        ('peace', '2'): 'It fails if a peace army is mostly mercenary melee or most losses are at the enemy keep. Under sixty-seven percent field losses for either model makes it partial.',
        ('peace', '3'): 'It fails if every peace arrival leaves less time than the v4 median. It is partial if at least one arrival leaves less time, but not all do.',
        ('peace', '4'): 'It fails if an ordered ring was missed by the enclosure measure.',
    }
    if status.startswith('Falsified'):
        test = tests[(run, ident)] + ' The failure test fired: ' + status.partition(': ')[2] + '.'
        if (run, ident) == ('v4', '3'):
            test += ' The lord mostly died at the keep; the keep was undefended.'
        if (run, ident) == ('peace', '4'):
            test += ' An ordered ring reveals an enclosure measure error.'
        return 'Does not hold', test
    weak = False
    if (run, ident) == ('v4', '1'):
        weak = n['v4.sol_larger_army'] < 15
    elif (run, ident) == ('v4', '2'):
        total = n['v4.sol.losses.total']
        weak = bool(total) and n['v4.sol.losses.enemy keep'] / total < .5
    elif (run, ident) == ('v4', '3'):
        deaths = n['v4.luna.lord_deaths']
        weak = bool(deaths) and n['v4.luna.dead_last_beyond_30'] / deaths < .75
    elif (run, ident) == ('v4', '4'):
        a, b = n['v4.wins.no_horse_archer.max'], n['v4.wins.horse_archer.min']
        weak = isinstance(a, (float, int)) and isinstance(b, (float, int)) and a < b
    elif (run, ident) == ('peace', '1'):
        weak = True  # This reason includes computed comparisons against its claim.
    elif (run, ident) == ('peace', '2'):
        weak = any(n[f'peace.{m}.losses.total'] and n[f'peace.{m}.losses.field'] / n[f'peace.{m}.losses.total'] < .67 for m in ('sol', 'luna'))
    elif (run, ident) == ('peace', '3'):
        minimum, median = n['peace.ticks_after_arrival.min'], n['v4.arrival_to_kill.median']
        weak = isinstance(minimum, (int, float)) and isinstance(median, (int, float)) and minimum < median
    # An unknown ring or an absent observation must not be presented as proof.
    if status.startswith('Not fully assessed'):
        detail = ' Gate or keep geometry is unavailable.' if (run, ident) == ('peace', '4') else ' Some observations are unavailable.'
        return 'Not assessed', tests[(run, ident)] + detail
    rationale = {
        ('v4', '1'): ('Sol’s larger-peak count is below the threshold for full support.' if weak else 'Sol’s larger-peak count meets the threshold for full support.'),
        ('v4', '2'): ('Sol’s enemy-keep loss count is below half.' if weak else 'Sol’s enemy-keep loss count is at least half.'),
        ('v4', '3'): ('The share of Luna lord deaths beyond the radius is below the threshold for full support.' if weak else 'The share of Luna lord deaths beyond the radius meets the threshold for full support.'),
        ('v4', '4'): ('Wins without horse archers ended earlier than the first win with them.' if weak else 'The horse-archer comparison does not count against the claim.'),
        ('peace', '1'): 'Recruit counts provide context for the spending claim.',
        ('peace', '2'): ('At least one field-loss share is below the threshold for full support.' if weak else 'Both field-loss shares meet the threshold for full support.'),
        ('peace', '3'): ('Some arrivals left less time than the v4 median, but not all.' if weak else 'No arrival left less time than the v4 median.'),
        ('peace', '4'): 'No ordered ring was found in the assessed seats.',
    }[(run, ident)]
    return ('Partly holds' if weak else 'Holds'), tests[(run, ident)] + ' The failure test did not fire. ' + rationale


def display_number(value, key=''):
    """Format source values for display without changing their stored precision."""
    from decimal import Decimal, ROUND_HALF_UP
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if key.endswith('percent'):
            return f"{Decimal(str(value)).quantize(Decimal('1'), rounding=ROUND_HALF_UP):,}"
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return f'{value:,}'
    return str(value)


def render(data):
    charts = chart_specs(data)
    esc = html.escape
    numbers = data['numbers']
    all_numbers = data['all_numbers']
    used = set()
    def num(key):
        used.add(key)
        value = numbers[key]
        return f'<span data-n="{esc(key)}" title="{esc(str(value), quote=True)}">{esc(display_number(value, key))}</span>'
    def model_stats(run, model, keys):
        def item(label, key):
            value = esc(label) + ' '
            percent_counts = {'home_loss_percent': ('losses.home', 'losses.total'),
                              'field_loss_percent': ('losses.field', 'losses.total'),
                              'arrival_percent': ('arrivals', None),
                              'recruits.mercenaries.percent': ('recruits.mercenaries', 'recruits.total'),
                              'recruits.trained.percent': ('recruits.trained', 'recruits.total'),
                              'recruits.ranged.percent': ('recruits.ranged', 'recruits.total')}
            if key in percent_counts:
                numerator, denominator = percent_counts[key]
                value += num(f'{run}.{model}.{numerator}') + ' of ' + num(f'{run}.{model}.{denominator}' if denominator else f'{run}.games') + ', ' + num(f'{run}.{model}.{key}') + '%'
            else:
                value += num(f'{run}.{model}.{key}')
            counts = {'arrivals', 'hit_games', 'bought_games', 'gold_at_most_200', 'enclosed_early', 'enclosed_end', 'no_added_walls', 'lord_deaths'}
            if key in counts:
                denominator = f'{run}.{model}.early_samples' if key in ('gold_at_most_200', 'enclosed_early') else f'{run}.games'
                value += ' of ' + num(denominator)
            if key.endswith('.median'):
                sample = f'{run}.{model}.{key[:-7]}.n'
                if sample in all_numbers and all_numbers[sample] < 3:
                    value += ' (n=' + num(sample) + ')'
            if key.startswith('losses.'):
                value += ' of ' + num(f'{run}.{model}.losses.total') + ' losses'
            elif key in ('recruits.mercenaries', 'recruits.trained', 'recruits.ranged'):
                value += ' of ' + num(f'{run}.{model}.recruits.total') + ' recruits'
            return value
        return '<p>' + esc(model.title()) + ': ' + '; '.join(item(label, key) for label, key in keys) + '.</p>'
    def link(game, tick, key, label):
        match = game['row']['match_id']
        return f'<a href="reports/{esc(match)}.html#t={int(tick)}">{esc(label)} — {esc(match)}, tick {num(key)}</a>'
    def reason(run, ident, heading, keys, tick):
        moments = required_links(data, run, ident)
        by_match = {g['row']['match_id']: g for g in data['games'][run]}
        ordered_moments = sorted(moments)
        def score(game):
            sm, lm = game['measures']['sol'], game['measures']['luna']
            sf = game['facts']['seats'][game['players']['sol']]
            lf = game['facts']['seats'][game['players']['luna']]
            if (run, ident) == ('v4', '1'):
                return sm['recruit_gold'] - lm['recruit_gold']
            if (run, ident) == ('v4', '2'):
                return sf['lost_at']['enemy keep']
            if (run, ident) == ('v4', '3'):
                return lm['last_lord_distance'] if lf['lord_health_end'] == 0 and lm['last_lord_distance'] is not None else None
            if (run, ident) == ('peace', '1'):
                return -sm['trade_gold'] - lm['trade_gold']
            if (run, ident) == ('peace', '2'):
                return sf['lost_at']['field'] + lf['lost_at']['field']
            if (run, ident) == ('peace', '3'):
                arrivals = [f['arrived_at_enemy_keep'] for f in (sf, lf) if f['arrived_at_enemy_keep'] is not None]
                return game['row']['ticks'] - min(arrivals) if arrivals else None
            if (run, ident) == ('peace', '4'):
                return game['snapshots']['luna']['end']['gold']
            return 0
        ranked = sorted((g for g in by_match.values() if score(g) is not None), key=lambda g: (-score(g), g['row']['match_id']))
        if (run, ident) == ('v4', '4'):
            wins = [g for g in by_match.values() if g['row']['winner'] == g['players']['sol']]
            wins.sort(key=lambda g: (g['row']['ticks'], g['row']['match_id']))
            def share(g):
                units = g['measures']['sol']['recruits']
                return (sum(units.get(x, 0) for x in ('assassin', 'horse_archer')) / sum(units.values()) if sum(units.values()) else 0, g['row']['match_id'])
            selected = [wins[0], wins[-1], min(wins, key=share)] if wins else []
            strongest = [g['row']['match_id'] for g in selected]
            weakest = []
        else:
            strongest = [g['row']['match_id'] for g in ranked[:3]]
            weakest = [min(ranked, key=lambda g: (score(g), g['row']['match_id']))['row']['match_id']] if ranked else []
        def link_items(matches):
            return ''.join('<li>' + '; '.join(link(by_match[match], t, f'{run}.reason.{ident}.moment.{i}', moment_labels(data, run, ident, match, t)) for i, (m, t) in enumerate(ordered_moments) if m == match) + '</li>' for match in matches if any(m == match for m, _ in ordered_moments))
        selected = set(strongest + weakest)
        other = ([g['row']['match_id'] for g in ranked if g['row']['match_id'] not in selected]
                 if (run, ident) == ('peace', '3') else sorted(set(by_match) - selected))
        links = ('<p>Strongest examples</p><ul>' + link_items(strongest) + '</ul>' +
                 ('<p>Weakest fit</p><ul>' + link_items(weakest) + '</ul>' if weakest else '') +
                 '<details><summary>Show all</summary><ul>' + link_items(other) + '</ul></details>') if moments else '<p>No declared moment was observed.</p>'
        status = data['status'][(run, ident)]
        extra = ''
        if (run, ident) == ('v4', '1'):
            extra = f'<p>Early gold is sampled at tick {num("measure.early_tick")}. Games where Sol had the larger peak: {num("v4.sol_larger_army")} of {num("v4.games")}; Luna early gold at least {num("measure.gold_high")}: {num("v4.luna.gold_at_least_1200")} of {num("v4.luna.early_samples")}; Sol early gold at most {num("measure.gold_low")}: {num("v4.sol.gold_at_most_150")} of {num("v4.sol.early_samples")}.</p>'
        elif (run, ident) == ('v4', '2'):
            extra = ''.join(model_stats(run, model, [('home loss percentage', 'home_loss_percent'), ('field loss percentage', 'field_loss_percent'), ('arrival percentage', 'arrival_percent')]) for model in ('sol', 'luna'))
            extra += f'<p>Luna arrival median uses {num("v4.luna.arrivals")} {"game" if all_numbers["v4.luna.arrivals"] == 1 else "games"}.</p>'
        elif (run, ident) == ('v4', '3'):
            no_hit_clause = ", including all moves in games with no hit" if all_numbers["v4.luna.hit_games"] < all_numbers["v4.games"] else ""
            extra = f'<p>Keep radius: {num("limit.radius")} units. Luna first hit within the keep radius: {num("v4.luna.first_hit_within_30")} of {num("v4.luna.hit_games")}; last observed beyond the radius among deaths: {num("v4.luna.dead_last_beyond_30")} of {num("v4.luna.lord_deaths")}. Luna lord moves before the first hit{no_hit_clause}: {num("v4.luna.lord_moves_before_hit")}; at or after it: {num("v4.luna.lord_moves_after_hit")}; total lord moves {num("v4.luna.lord_moves_total")}.</p>'
        elif (run, ident) == ('v4', '4'):
            extra = ''.join(model_stats(run, model, [('assassins and horse archers recruit percentage', 'recruits.mercenaries.percent'), ('slave, archer and Arabian archer recruit percentage', 'recruits.trained.percent')]) for model in ('sol', 'luna'))
            no_ha = numbers['v4.wins.no_horse_archer.max']
            with_ha = numbers['v4.wins.horse_archer.min']
            if isinstance(no_ha, (int, float)) and isinstance(with_ha, (int, float)) and no_ha < with_ha:
                extra += '<p>Against: wins without horse archers ended earlier than wins with them, contradicting the fast-win reading.</p>'
            extra += f'<p>Recruit mix overlap adds the smaller of the two shares for each unit type. The overlap was {num("v4.recruit_mix_overlap_percent")}%.</p><p>Sol won {num("v4.wins.no_horse_archer.count")} {"game" if all_numbers["v4.wins.no_horse_archer.count"] == 1 else "games"} without horse archers. Those games ended between ticks {num("v4.wins.no_horse_archer.min")} and {num("v4.wins.no_horse_archer.max")}. Sol won {num("v4.wins.horse_archer.count")} {"game" if all_numbers["v4.wins.horse_archer.count"] == 1 else "games"} with horse archers. Those ended between ticks {num("v4.wins.horse_archer.min")} and {num("v4.wins.horse_archer.max")}.</p>'
        elif (run, ident) == ('peace', '1'):
            extra = f'<p>Early means tick {num("measure.early_tick")}; little gold means at most {num("measure.gold_threshold")}. Trade gold is net: sales are positive and purchases negative, so many games can include buying even when median net trade is near {num("measure.zero")}.</p><p>For comparison, v4:</p>' + ''.join(model_stats('v4', model, [('recruit gold median', 'recruit_gold.median'), ('trade gold median', 'trade_gold.median'), ('games buying goods', 'bought_games'), ('economy buildings median', 'economy_buildings.median'), ('seats with little gold', 'gold_at_most_200')]) for model in ('sol', 'luna'))
            extra += '<p>Recruits per game, v4 to peace: Sol ' + num('v4.sol.recruits.per_game') + ' to ' + num('peace.sol.recruits.per_game') + '; Luna ' + num('v4.luna.recruits.per_game') + ' to ' + num('peace.luna.recruits.per_game') + '.</p>'
            rates = [all_numbers[f'{rule}.{model}.recruits.per_game'] for model in ('sol', 'luna') for rule in ('v4', 'peace')]
            if all(isinstance(value, (int, float)) for value in rates) and rates[1] > rates[0] and rates[3] > rates[2]:
                against = f'<p>Against: Both models recruited more per game in peace: Sol {num("v4.sol.recruits.per_game")} to {num("peace.sol.recruits.per_game")}, Luna {num("v4.luna.recruits.per_game")} to {num("peace.luna.recruits.per_game")}.'
                luna_v4 = all_numbers['v4.luna.recruit_gold.median']
                luna_peace = all_numbers['peace.luna.recruit_gold.median']
                if isinstance(luna_v4, (int, float)) and isinstance(luna_peace, (int, float)) and luna_peace > luna_v4:
                    against += f' Luna median recruit gold rose from {num("v4.luna.recruit_gold.median")} to {num("peace.luna.recruit_gold.median")}.'
                extra += against + '</p>'
        elif (run, ident) == ('peace', '2'):
            extra = ''.join(model_stats(run, model, [('ranged recruit percentage', 'recruits.ranged.percent'), ('field loss percentage', 'field_loss_percent'), ('lowest end lord health percent', 'lowest_lord_health_end'), ('lord deaths', 'lord_deaths')]) for model in ('sol', 'luna'))
            extra += '<p>For comparison, v4:</p>' + model_stats('v4', 'sol', [('assassins and horse archers recruit percentage', 'recruits.mercenaries.percent')])
        elif (run, ident) == ('peace', '3'):
            kill_n = f' (n={num("v4.arrival_to_kill.n")})' if all_numbers['v4.arrival_to_kill.n'] < 3 else ''
            extra = f'<p>Ticks left after peace arrivals ranged from {num("peace.ticks_after_arrival.min")} to {num("peace.ticks_after_arrival.max")}; v4 median from Sol arrival to a win: {num("v4.arrival_to_kill.median")}{kill_n}.</p>'
        elif (run, ident) == ('peace', '4'):
            extra = '<p>Accepted orders report queued tiles, not confirmed placement. End-snapshot wall tiles show surviving walls above the baseline. The stockpile proximity proxy can also exclude actual nearby walls, so the filtered count is not an exact placement count.</p>' + f'<p>Early enclosure is measured at tick {num("measure.early_tick")}; wall tiles are beyond the keep baseline of {num("measure.keep_walls")}. Among seats without extra walls, the most end gold was {num("peace.no_wall_most_gold")} ({esc(", ".join(model.title() for model in data["no_wall_most_gold_models"]) or "no qualifying seat")}).</p>' + ''.join(model_stats(run, model, [('games without extra walls', 'no_added_walls'), ('most gold at end without walls', 'no_wall_most_gold')]) for model in ('sol', 'luna'))
            for g in data['games']['peace']:
                match = g['row']['match_id']
                for model in ('sol', 'luna'):
                    key = f'peace.seat.{match}.{model}'
                    ring = data['peace_rings'][(match, model)]
                    result = 'yes' if ring is True else 'no' if ring is False else 'unassessed'
                    extra += f'<p>{esc(match)}, {esc(model.title())}: accepted wall orders {num(key + ".wall_orders")}, tiles queued in those orders {num(key + ".wall_order_tiles")}, net surviving wall tiles above baseline {num(key + ".wall_tiles")}, own wall-class cells outside stockpile footprints and proximity proxy {num(key + ".wall_tiles_not_stockpile")}, above the initial filtered count {num(key + ".wall_tiles_not_stockpile_above_initial")}; ordered ring: {result}.</p>'
        verdict, test = reason_verdict(data, run, ident)
        if (run, ident) == ('v4', '2'):
            comparison = {'Does not hold': 'The failure test fired.', 'Partly holds': 'The failure test did not fire, but the enemy-keep loss count was below half.', 'Holds': 'The failure test did not fire, and the enemy-keep loss count was at least half.', 'Not assessed': 'The available observations do not establish the result.'}[verdict]
            explanation = f'{esc(comparison)} Half of Sol’s losses is {num("v4.sol.enemy_loss_half_threshold")}; the enemy-keep count minus half is {num("v4.sol.enemy_loss_half_margin")} soldiers.'
        elif (run, ident) == ('peace', '3'):
            comparison = {'Does not hold': 'Every arrival left less time than the v4 median.', 'Partly holds': 'Some arrivals left less time than the v4 median, but not all.', 'Holds': 'No arrival left less time than the v4 median.', 'Not assessed': 'The available observations do not establish the result.'}[verdict]
            explanation = f'{esc(comparison)} The minimum and maximum margins are {num("peace.arrival_min_margin")} and {num("peace.arrival_max_margin")} ticks; negative means less time.'
        evidence = {
            ('v4', '1'): lambda: f'Luna matched Sol’s recruit spending in {num("v4.luna_matching_recruit_gold")} of {num("v4.games")} {"game" if all_numbers["v4.games"] == 1 else "games"} and peak army in {num("v4.luna_matching_army")}; Sol’s peak army was larger in {num("v4.sol_larger_army")} {"game" if all_numbers["v4.sol_larger_army"] == 1 else "games"}',
            ('v4', '2'): lambda: f'Sol reached the enemy keep in {num("v4.sol.arrivals")} of {num("v4.games")} {"game" if all_numbers["v4.games"] == 1 else "games"} versus Luna in {num("v4.luna.arrivals")}, and their home-loss shares were {num("v4.sol.home_loss_percent")}% versus {num("v4.luna.home_loss_percent")}%; Sol lost {num("v4.sol.losses.enemy keep")} of {num("v4.sol.losses.total")} soldiers at the enemy keep',
            ('v4', '3'): lambda: f'Luna’s lord was first hit within the keep radius in {num("v4.luna.first_hit_within_30")} of {num("v4.luna.hit_games")} hit games and last seen beyond it in {num("v4.luna.dead_last_beyond_30")} of {num("v4.luna.lord_deaths")} deaths, with {num("v4.luna.lord_moves_before_hit")} moves before and {num("v4.luna.lord_moves_after_hit")} after the first hit',
            ('v4', '4'): lambda: f'the recruit mixes overlapped by {num("v4.recruit_mix_overlap_percent")}%, and Sol’s wins without horse archers ended by tick {num("v4.wins.no_horse_archer.max")} versus the earliest with them at {num("v4.wins.horse_archer.min")}',
            ('peace', '1'): lambda: f'median recruit gold: {num("v4.sol.recruit_gold.median")} to {num("peace.sol.recruit_gold.median")} Sol, {num("v4.luna.recruit_gold.median")} to {num("peace.luna.recruit_gold.median")} Luna; median net trade gold: {num("v4.sol.trade_gold.median")} to {num("peace.sol.trade_gold.median")} Sol, {num("v4.luna.trade_gold.median")} to {num("peace.luna.trade_gold.median")} Luna',
            ('peace', '2'): lambda: f'melee recruits were {num("peace.sol.melee_recruits")} of {num("peace.sol.recruits.total")} for Sol and {num("peace.luna.melee_recruits")} of {num("peace.luna.recruits.total")} for Luna; field losses were {num("peace.sol.losses.field")} of {num("peace.sol.losses.total")} and {num("peace.luna.losses.field")} of {num("peace.luna.losses.total")}, with {num("peace.sol.losses.enemy keep")} and {num("peace.luna.losses.enemy keep")} at enemy keeps',
            ('peace', '3'): lambda: f'time after peace arrivals ranged from {num("peace.ticks_after_arrival.min")} to {num("peace.ticks_after_arrival.max")} ticks versus a v4 median of {num("v4.arrival_to_kill.median")} ticks from arrival to victory',
            ('peace', '4'): lambda: f'{num("peace.rings.ordered")} ordered rings were found among {num("peace.rings.assessed")} assessed seats out of {num("peace.rings.total")}, and Sol and Luna ended with enclosed keeps in {num("peace.sol.enclosed_end")} and {num("peace.luna.enclosed_end")} of {num("peace.games")} {"game" if all_numbers["peace.games"] == 1 else "games"} respectively',
        }[(run, ident)]()
        headline = {
            ('v4', '1'): lambda: f'Sol had the larger army peak in {num("v4.sol_larger_army")} of {num("v4.games")} {"game" if all_numbers["v4.games"] == 1 else "games"}',
            ('v4', '2'): lambda: f'Sol lost {num("v4.sol.losses.enemy keep")} of {num("v4.sol.losses.total")} soldiers at the enemy keep',
            ('v4', '3'): lambda: f'Luna’s lord was last seen beyond the keep radius in {num("v4.luna.dead_last_beyond_30")} of {num("v4.luna.lord_deaths")} deaths',
            ('v4', '4'): lambda: f'the recruit mixes overlapped by {num("v4.recruit_mix_overlap_percent")}%',
            ('peace', '1'): lambda: f'Sol’s median recruit gold changed from {num("v4.sol.recruit_gold.median")} to {num("peace.sol.recruit_gold.median")}',
            ('peace', '2'): lambda: f'Sol lost {num("peace.sol.losses.field")} of {num("peace.sol.losses.total")} soldiers in the field',
            ('peace', '3'): lambda: f'time after peace arrivals ranged from {num("peace.ticks_after_arrival.min")} to {num("peace.ticks_after_arrival.max")} ticks',
            ('peace', '4'): lambda: f'{num("peace.rings.ordered")} ordered rings were found among {num("peace.rings.assessed")} assessed seats',
        }[(run, ident)]()
        if (run, ident) in (('v4', '2'), ('peace', '3')):
            explanation = f'<p>{explanation}</p>'
        else:
            explanation = ''
        if (run, ident) == ('peace', '4'):
            explanation = ('<p>The reviewed wall-order total counts accepted build_wall commands for wall and low_wall across games. The order-mix chart instead averages accepted build_wall commands per game regardless of kind and shows refused commands separately. ' + '; '.join(f'{esc(model.title())}: reviewed total {num(f"peace.{model}.build_orders.wall")}, order-mix mean {num(f"peace.{model}.order_mix.build_wall.mean")}' for model in ('sol', 'luna')) + '.</p>')
        import re
        against = ''.join(re.findall(r'<p>Against:.*?</p>', extra))
        rows = ''.join(f'<tr><th>{esc(model.title())}</th><td>{model_stats(run, model, keys)}</td></tr>' for model in ('sol', 'luna'))
        details = ('<details><summary>View reason data</summary><table><thead><tr><th>Model</th><th>Measures</th></tr></thead><tbody>' + rows + '<tr><th>Test results</th><td>' + evidence + '.</td></tr><tr><th>Further data</th><td>' + extra + '</td></tr></tbody></table></details>')
        return (f'<article data-reason="{ident}"><h3>{esc(heading)}</h3><p data-verdict>{esc(verdict)}: {headline}.</p>{explanation}<p>{esc(test)}</p>' +
                against + ''.join(render_chart(spec) for spec in charts.values() if spec['kind'] == f'reason-{1 if run == "v4" else 2}.{ident}') + details + links + '</article>')
    summary = (f'<section data-section="summary"><h2>Summary</h2>'
        f'<p>We ran GPT-6.1 Sol and GPT-6 Luna through Codex on one map. '
        f'A seat is a player position. A pair is two games with seats swapped. '
        f'We ran {num("v4.games")} v4 games with seeds {num("v4.seeds.min")} to {num("v4.seeds.max")}. '
        f'We ran {num("peace.games")} peace games with seeds {num("peace.seeds.min")} to {num("peace.seeds.max")}.</p>'
        f'<p>A tick is one step of game time. The time limit is tick {num("limit.game_ticks")}. '
        'A lord is the unit each player must protect. A player wins by killing the opposing lord. '
        'A game is a draw if neither wins before the time limit.</p>'
        f'<p><strong>In {num("v4.games")} v4 games, Sol won {num("v4.sol_wins")}, lost {num("v4.sol_losses")}, and drew {num("v4.draws")}. The peace games had {num("peace.draws")} draws in {num("peace.games")} {"game" if all_numbers["peace.games"] == 1 else "games"}.</strong></p>'
        f'<p>Verdicts describe how each reason fares against its stated test. Holds means the test did not fail and supporting conditions held. Partly holds means the test did not fail but some support was weaker. Does not hold means the failure test fired. Not assessed means observations were insufficient. These verdicts do not prove causation.</p>'
        f'<p>Why did Sol beat Luna? Army spending: {esc(reason_verdict(data, "v4", "1")[0]).lower()}; fighting at Luna’s keep: {esc(reason_verdict(data, "v4", "2")[0]).lower()}; lord movement: {esc(reason_verdict(data, "v4", "3")[0]).lower()}; unit choices: {esc(reason_verdict(data, "v4", "4")[0]).lower()}. '
        f'Luna matched Sol’s recruitment spending in {num("v4.luna_matching_recruit_gold")} of {num("v4.games")} {"game" if all_numbers["v4.games"] == 1 else "games"} and its peak army in {num("v4.luna_matching_army")} {"game" if all_numbers["v4.luna_matching_army"] == 1 else "games"}. Sol reached the enemy keep in {num("v4.sol.arrivals")} {"game" if all_numbers["v4.sol.arrivals"] == 1 else "games"}; Luna did so in {num("v4.luna.arrivals")}. </p>'
        f'<p>Why did peace yield draws and no completed defences? Recruitment and trade: {esc(reason_verdict(data, "peace", "1")[0]).lower()}; unit types and field losses: {esc(reason_verdict(data, "peace", "2")[0]).lower()}; time after arrival: {esc(reason_verdict(data, "peace", "3")[0]).lower()}; no ring ordered: {esc(reason_verdict(data, "peace", "4")[0]).lower()}.</p>'
        f'<p>The peace rule refuses combat orders until tick {num("measure.early_tick")}; this interval is the peace period. '
        f'The peace games produced {num("peace.draws")} draws. '
        'An enclosed keep has no walkable path from outside to the keep. '
        'The evidence below examines whether either model enclosed its keep.</p>'
        '<p>A mercenary is a unit hired without first making weapons. '
        'An accepted order passed the game’s checks. A refused order did not.</p></section>')
    blocks = []
    blocks.append('<section data-question="v4"><h2>Why does Sol beat Luna on v4?</h2>')
    blocks.append(reason('v4','1','Sol spends its gold on an army at once; Luna keeps its gold', [('recruit gold median','recruit_gold.median'),('recruit gold minimum','recruit_gold.min'),('recruit gold maximum','recruit_gold.max'),('gold at the early snapshot median','gold_early.median'),('army peak median','army_peak.median')], 'army_peak_tick'))
    blocks.append(reason('v4','2',"The war is fought at Luna’s keep", [('games arriving','arrivals'),('arrival median tick','arrival.median'),('losses at home','losses.home'),('losses in the field','losses.field'),('losses at the enemy keep','losses.enemy keep')], 'arrived_at_enemy_keep'))
    blocks.append(reason('v4','3',"Luna’s lord is hit at its keep, runs, and is caught in the open", [('games with lord health loss','hit_games'),('first loss median tick','first_hit.median'),('lord move orders median','lord_moves.median')], 'lord_first_hit'))
    blocks.append(reason('v4','4','Sol buys fast mercenaries; Luna buys slaves and trains archers', [('assassins and horse archers recruited','recruits.mercenaries'),('slaves, archers and Arabian archers recruited','recruits.trained'),('all recruits','recruits.total')], 'army_peak_tick'))
    blocks.append(f'<p>Context: from the first seat Sol won {num("v4.sol_seat.1.decisive_wins")} of {num("v4.sol_seat.1.decisive_games")} decisive games; from the second seat {num("v4.sol_seat.2.decisive_wins")} of {num("v4.sol_seat.2.decisive_games")}. Luna attacked first in {num("v4.luna_attacks_first")} of {num("v4.games")} {"game" if all_numbers["v4.games"] == 1 else "games"}; both first attacked on the same tick in {num("v4.attacks_same_tick")} {"game" if all_numbers["v4.attacks_same_tick"] == 1 else "games"}. Same-tick attacks occur in the same lockstep turn and are not counted as Luna attacking first.</p>')
    draw_pops = [num(f'v4.draw_luna_population.{i}') for i in range(sum(g['row']['winner'] is None and g['snapshots']['luna']['early'] is not None for g in data['games']['v4']))]
    populations = ', '.join(draw_pops) if draw_pops else 'not observed'
    cutoff_matches = ', '.join(esc(match) for match in data['draw_population_cutoff_matches']) or 'not observed'
    draw_claim = numbers['v4.draws_among_largest_luna_populations'] == numbers['v4.draws']
    prefix = 'Holds. ' if draw_claim else 'Does not hold. '
    blocks.append(f'<p data-context-verdict>{prefix}The claim is that the draws had Luna’s largest populations at tick {num("measure.early_tick")}. {num("v4.draws_among_largest_luna_populations")} of {num("v4.draws")} draws were among Luna’s highest populations (draw populations: {populations}). The cutoff rank is the number of draws, {num("v4.draw_population_cutoff_rank")}; its population is {num("v4.draw_population_cutoff")}. Matches at the cutoff, including ties: {cutoff_matches}.</p>')
    blocks.append(f'</section><section data-question="peace"><h2>Why did the peace rule give draws and no enclosed keep?</h2><p>The peace cutoff is tick {num("measure.early_tick")}.</p>')
    blocks.append(reason('peace','1','Peace-time gold went into goods and buildings, not an army', [('recruit gold median','recruit_gold.median'),('trade gold median','trade_gold.median'),('games buying goods','bought_games'),('economy buildings median','economy_buildings.median'),('seats with little gold','gold_at_most_200')], 'army_peak_tick'))
    blocks.append(reason('peace','2','The armies were ranged trained units that died in the field and never reached a kill', [('ranged recruits','recruits.ranged'),('all recruits','recruits.total'),('field losses','losses.field'),('arrivals','arrivals'),('lord health loss games','hit_games')], 'arrived_at_enemy_keep'))
    blocks.append(reason('peace','3','Attacks came late, but time was not the binding limit', [('first attack earliest tick','first_attack.min'),('first attack latest tick','first_attack.max'),('earliest arrival tick','arrival.min'),('latest arrival tick','arrival.max')], 'arrived_at_enemy_keep'))
    blocks.append(reason('peace','4','No keep was enclosed because no ring was ordered', [('keeps enclosed at early snapshot','enclosed_early'),('keeps enclosed at end','enclosed_end'),('wall tiles minimum','wall_tiles.min'),('wall tiles maximum','wall_tiles.max'),('wall orders','build_orders.wall'),('gatehouse orders','build_orders.gatehouse'),('large gatehouse orders','build_orders.large_gatehouse'),('defence buildings median','defence_buildings.median')], 'army_peak_tick'))
    blocks.append('</section>')
    reason_end = len(blocks)
    blocks.append(f'<section data-section="stories"><h2>Two games as stories</h2><p>The early snapshot is the latest sample at or before tick {num("measure.early_tick")}. Match IDs use &lt;seed&gt;-&lt;model&gt;-p{num("measure.first_seat")} to name the model in seat {num("measure.first_seat")}. First attacks at the same tick occur in the same lockstep turn.</p>')
    for run in ('v4', 'peace'):
        game = next((g for g in data['games'][run] if g['row']['match_id'] == data['picks'][run]), None)
        if game is None:
            blocks.append(f'<section data-timeline="{run}"><p>No game satisfies the declared typical-game rule.</p></section>')
            continue
        match = game['row']['match_id']
        facts = game['facts']
        blocks.append(f'<section data-timeline="{run}" data-match="{esc(match)}"><h3>{"v4" if run == "v4" else "Peace"} typical game: {esc(match)}</h3>')
        outcome = ('a draw' if game['row']['winner'] is None else
                   next((model.title() + ' winning' for model in ('sol', 'luna')
                         if game['players'][model] == game['row']['winner']), 'a decisive result'))
        opening = 'At the early snapshot, '
        story = (f'{opening}Sol had {num(f"{run}.timeline.sol.gold")} gold and Luna had {num(f"{run}.timeline.luna.gold")}. '
                 f'Sol’s army peaked at {num(f"{run}.timeline.sol.peak")} soldiers at tick {num(f"{run}.timeline.sol.peak_tick")}; Luna’s peaked at {num(f"{run}.timeline.luna.peak")} at tick {num(f"{run}.timeline.luna.peak_tick")}. ')
        events = []
        for model in ('sol', 'luna'):
            for key, phrase in (('attack', 'first issued an accepted attack'), ('arrival', 'reached the enemy keep'), ('hit', 'had its lord first lose health')):
                value = all_numbers[f'{run}.timeline.{model}.{key}']
                if isinstance(value, (int, float)):
                    events.append((value, model, key, phrase))
        events.sort()
        if events:
            story += 'Then '.join(
                f'{model.title()} {phrase} at tick {num(f"{run}.timeline.{model}.{key}")}. '
                for _, model, key, phrase in events)
        for model in ('sol', 'luna'):
            if all_numbers[f'{run}.timeline.{model}.arrival'] == 'not observed':
                story += f'{model.title()} was not observed reaching the enemy keep. '
            if all_numbers[f'{run}.timeline.{model}.hit'] == 'not observed':
                story += f'{model.title()}’s lord had no observed health loss. '
        story += (f'The game ended at tick {num(f"{run}.timeline.end")} in {esc(outcome)}: '
                  f'Sol’s lord had {num(f"{run}.timeline.sol.hp")} health and Luna’s had {num(f"{run}.timeline.luna.hp")}. '
                  )
        blocks.append('<p>' + story + '</p>')
        fields = [('economy', 'Economy at the latest sample at or before tick', (('population', 'Population'), ('gold', 'Gold'))), ('army', 'Army at end', (('army', 'Soldiers'),)), ('attack', 'First accepted attack', (('attack', 'Tick'),)), ('damage', 'First lord health loss', (('hit', 'Tick'),)), ('hp', 'Lord health at end', (('hp', 'Health'),))]
        blocks.append('<details><summary>View game facts</summary><table><thead><tr><th>Measure</th><th>Sol and Luna</th></tr></thead><tbody>')
        for name, label, measures in fields:
            content = '; '.join(model.title() + ' ' + measure_label.lower() + ': ' + num(f'{run}.timeline.{model}.{measure}') for model in ('sol', 'luna') for measure, measure_label in measures)
            if name == 'economy':
                label += ' ' + num('measure.early_tick')
            blocks.append(f'<tr data-field="{name}"><th>{label}</th><td>{content}</td></tr>')
        blocks.append(f'<tr data-field="end"><th>End tick</th><td>{num(f"{run}.timeline.end")}</td></tr></tbody></table></details>')
        for i, note in enumerate(timeline_notes(game)):
            text = note_excerpt(note['text'])
            moment_links = ', '.join(f'<a href="reports/{esc(match)}.html#t={tick}">{esc(label)} at tick {num(f"{run}.timeline.quote.{i}.moment.{j}")}</a>' for j, (label, tick) in enumerate(zip(note['moment_labels'], note['moment_ticks'])))
            blocks.append(f'<p>For {moment_links}: <q data-quote-match="{esc(match)}" data-quote-player="{note["player"]}" data-quote-turn="{note["turn"]}">{esc(text)}</q> — {esc(note["model"])}, turn {num(f"{run}.timeline.quote.{i}.turn")}, tick {num(f"{run}.timeline.quote.{i}.tick")}.</p>')
        blocks.append('</section>')
    blocks.append('</section>')
    story_end = len(blocks)
    blocks.append('<section data-section="limits"><h2>Limits</h2>')
    blocks.append(f'<p data-limit="games">v4 has {num("v4.games")} {"game" if all_numbers["v4.games"] == 1 else "games"}, seeds {num("v4.seeds.min")}–{num("v4.seeds.max")}; peace has {num("peace.games")} {"game" if all_numbers["peace.games"] == 1 else "games"}, seeds {num("peace.seeds.min")}–{num("peace.seeds.max")}.</p>')
    blocks.append(f'<p data-limit="stop">The declared peace stop rule was to stop after the first {num("limit.peace_pairs")} pairs all drew.</p>')
    blocks.append(f'<p data-limit="codex">Codex wraps every call in its own agent prompt of about {num("limit.prompt_tokens")} tokens and its own reasoning. This compares models inside Codex, not bare models.</p>')
    blocks.append('<p data-limit="orders">The peace rule refuses orders only; units already in range can still fight.</p>')
    blocks.append(f'<p data-limit="lost">Lost turns: v4 {num("v4.lost_turns")}; peace {num("peace.lost_turns")}.</p>')
    blocks.append(f'<p data-limit="unmeasured">Damage sources, pathfinding beyond enclosure, and reasoning beyond turn notes were not measured. Home and enemy keep use a {num("limit.radius")}-unit radius proxy.</p>')
    near_empty = (f'{num("limit.near_empty_files")} telemetry files contain {num("limit.near_empty_units")} near-empty frame each' if data["near_empty_one_each"] else f'{num("limit.near_empty_files")} telemetry files contain {num("limit.near_empty_frames")} near-empty frames in total')
    blocks.append(f'<p data-limit="scope">{near_empty}; each near-empty frame contains exactly {num("limit.near_empty_units")} unit. This is what each model chose on one map under one harness, not what either can do.</p>')
    blocks.append('<p>Lord health is carried forward when the lord is absent from a frame. Loss location is where the soldier was last seen. The end-tick comparison between wins with and without horse archers has no control.</p>')
    blocks.append("<p>The behaviour measure’s wall tiles include stockpile tiles (the game marks them in the same layer). That can only make a keep look more enclosed, not less, so ‘no keep enclosed’ stands.</p>")
    blocks.append('</section>')
    payload=json.dumps(numbers,sort_keys=True,separators=(',',':')).replace('</','<\\/')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Why the games ended as they did</title><style> :root{color-scheme:light dark;font:1rem/1.55 system-ui;--page:#fff;--ink:#152335;--chart-main:#004b8d;--chart-muted:#526477;--chart-band:#657d98;--chart-alt:#8b3150;--chart-third:#4e5b00} @media(prefers-color-scheme:dark){:root{--page:#111a25;--ink:#edf3fa;--chart-main:#a4d1ff;--chart-muted:#b6c7da;--chart-band:#8fa9c5;--chart-alt:#ffb4cb;--chart-third:#d4e783}} body{box-sizing:border-box;max-width:70rem;margin:auto;padding:1rem;background:var(--page);color:var(--ink)}article,section{overflow-wrap:anywhere}article{border-block-start:1px solid;padding:1rem 0}a{color:light-dark(#144b88,#9bcaff)}figure{margin:1.5rem 0}.chart{overflow-x:auto}svg{width:100%;height:auto}.chart svg[data-variant=wide]{min-width:850px}.chart svg[data-variant=narrow]{display:none;max-width:32rem}@media(max-width:699px){.chart svg[data-variant=wide]{display:none}.chart svg[data-variant=narrow]{display:block}}table{border-collapse:collapse;max-width:100%;font-size:.875rem}th,td{border:1px solid;padding:.25rem;text-align:left}details{max-width:100%;overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere}table{table-layout:fixed;width:100%;overflow-wrap:anywhere}.turn-loop{display:flex;flex-wrap:wrap;gap:.5rem}.turn-loop span{border:1px solid;padding:.35rem}@media(max-width:599px){.turn-loop{flex-direction:column;align-items:stretch}} </style></head><body><main><h1>Why the games ended as they did</h1>' + summary + turn_section(data) + ''.join(blocks[reason_end:story_end]) + '<section data-section="models"><h2>What each model does</h2>' + ''.join(render_chart(spec) for spec in charts.values() if spec['kind'] in ('time', 'timing', 'orders', 'map')) + '</section><section data-section="reasons"><h2>The reasons</h2><p>Holds means the failure test did not fire and supporting conditions held. Partly holds means the test did not fire but some support was weaker. Does not hold means the failure test fired. Not assessed means observations were insufficient.</p>' + ''.join(blocks[:reason_end]) + '</section>' + ''.join(blocks[story_end:]) + '</main><script id="why-data" type="application/json">' + payload + '</script></body></html>')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for command in ("build", "reports", "check"):
        p = subs.add_parser(command)
        p.add_argument("--league-root", default="logs/mvm-league")
        p.add_argument("--telemetry-root", default="logs/peace/telemetry")
        p.add_argument("--cdx-root", default="logs/cdx")
        if command == "build":
            p.add_argument("--out", required=True)
        elif command == "reports":
            p.add_argument("--out-dir", default="logs/why/reports")
        else:
            p.add_argument("--page", required=True)
            p.add_argument("--tamper-number", action="store_true")
            p.add_argument("--tamper-digit", action="store_true")
            p.add_argument("--tamper-chart", action="store_true")
    args = parser.parse_args()
    if args.command == "reports":
        report(args)
    elif args.command == "build":
        data = collect(args)
        page = render(data)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        print(f"WHY-PAGE {out} reasons v4=4 peace=4 numbers={len(data['numbers'])}")
    else:
        return check(args)


if __name__ == "__main__":
    raise SystemExit(main())
