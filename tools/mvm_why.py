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
            else:
                chosen.append({**note, 'moment_labels': [label]})
    return chosen


def aggregate(data):
    """Compute source-backed measures without relying on serialized page data."""
    numbers = {"limit.prompt_tokens": 25000, "limit.radius": 30, "measure.early_tick": 4800, "measure.gold_threshold": 200, "measure.keep_walls": 25, "measure.gold_high": 1200, "measure.gold_low": 150, "measure.zero": 0, "measure.first_seat": 1, "limit.peace_pairs": 3}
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
            for model in ("sol", "luna"):
                seat = typical["players"][model]
                f = typical["facts"]["seats"][seat]
                snap = typical["snapshots"][model]["early"]
                for key, value in {"population": snap["population"] if snap else None, "gold": snap["gold"] if snap else None, "army": f["soldiers_end"],
                                   "attack": f["first_attack_order"], "hit": f["lord_first_hit"], "hp": f["lord_health_end"]}.items():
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
            for group, members in {"mercenaries": ("assassin", "horse_archer"),
                                   "trained": ("slave", "archer", "arabian_archer"),
                                   "ranged": ("slinger", "archer")}.items():
                count = sum(units.get(unit, 0) for unit in members)
                numbers[prefix + "recruits." + group] = count
                numbers[prefix + "recruits." + group + ".percent"] = round(100 * count / sum(units.values()), 1) if units else "not observed"
            for kind in ("wall", "gatehouse", "large_gatehouse"):
                numbers[prefix + "build_orders." + kind] = sum(measure(g)["build_orders"][kind] for g in games)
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
        if remaining and isinstance(v4_median, (int, float)):
            if all(t < v4_median for t in remaining):
                status[("peace", "3")] = "Falsified: every arrival left less time than the v4 median"
            else:
                status[("peace", "3")] = "Not falsified by arrival time remaining"
        rings = [(g, model, ordered_ring(g, model)) for g in peace for model in ('sol', 'luna')]
        data['peace_rings'] = {(g['row']['match_id'], model): ring for g, model, ring in rings}
        for g, model, ring in rings:
            prefix = f"peace.seat.{g['row']['match_id']}.{model}"
            numbers[prefix + '.wall_orders'] = g['measures'][model]['build_orders']['wall']
            numbers[prefix + '.wall_order_tiles'] = g['measures'][model]['wall_order_tiles']
            numbers[prefix + '.wall_tiles'] = max(0, g['snapshots'][model]['end']['wall_tiles'] - 25)
            numbers[prefix + '.wall_tiles_not_stockpile'] = wall_tiles_not_stockpile(g['tel'], g['players'][model], g['tel']['economy'][-1][0])
            numbers[prefix + '.wall_tiles_not_stockpile_above_initial'] = max(0, numbers[prefix + '.wall_tiles_not_stockpile'] - wall_tiles_not_stockpile(g['tel'], g['players'][model], g['tel']['economy'][0][0]))
        if any(ring is True and not g['snapshots'][model]['end']['enclosed'] for g, model, ring in rings):
            status[("peace", "4")] = "Falsified: an ordered ring surrounds the keep but the enclosure measure missed it"
        elif any(ring is None for _, _, ring in rings):
            status[("peace", "4")] = "Not fully assessed: gate or keep geometry is unavailable"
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
        return {(g['row']['match_id'], g['row']['ticks']) for g in (wins[0], wins[-1])} if wins else set()
    if run == 'peace' and reason == '3':
        arrivals = [(g['facts']['seats'][g['players'][model]]['arrived_at_enemy_keep'], g['row']['match_id'])
                    for g in games for model in ('sol', 'luna') if g['facts']['seats'][g['players'][model]]['arrived_at_enemy_keep'] is not None]
        if not arrivals:
            return set()
        tick, match = min(arrivals)
        return {(match, tick)}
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


def check_page(page_path, data, html=None):
    """Compare rendered page content and links to freshly collected source facts."""
    page_path = Path(page_path)
    if html is None:
        html = page_path.read_text(encoding='utf-8')
    parser = _WhyParser()
    parser.feed(html)
    nodes = list(_why_walk(parser.root))
    errors = []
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
        if key not in expected or key not in embedded or embedded[key] != expected[key] or node.text().strip() != str(expected[key]):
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
        if node.tag in {'script', 'style', 'head', 'title'} or 'data-n' in node.attrs or 'data-quote-match' in node.attrs or 'hidden' in node.attrs or node.attrs.get('aria-hidden') == 'true':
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
            if observed != required_links(data, question, reason.attrs.get('data-reason')):
                errors.append('reason-moments-' + question + '-' + str(reason.attrs.get('data-reason')))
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
    if not args.tamper_number and not args.tamper_digit:
        return 0 if check_page(path, data, original) else 1
    caught = 0
    if args.tamper_number:
        altered, count = re.subn(r'(<[^>]+data-n="[^"]+"[^>]*>)([^<]+)', lambda m: m.group(1) + m.group(2) + "9", original, count=1)
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            ok = check_page(path, data, altered) if count else True
        lines = capture.getvalue().splitlines()
        for line in lines:
            if line.startswith("WHY-CHECK FAIL"):
                print(line)
        caught += not ok
    if args.tamper_digit:
        altered, count = re.subn(r'(<body[^>]*>)', r'\g<1>9', original, count=1, flags=re.I)
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            ok = check_page(path, data, altered) if count else True
        lines = capture.getvalue().splitlines()
        for line in lines:
            if line.startswith("WHY-CHECK FAIL"):
                print(line)
        caught += not ok
    total = int(args.tamper_number) + int(args.tamper_digit)
    print(f"TAMPER-CAUGHT {caught}/{total}")
    return 0 if caught == total else 1


"""Render source-backed why-page content; imported only during development."""
import html
import json


def render(data):
    esc = html.escape
    numbers = data['numbers']
    all_numbers = data['all_numbers']
    used = set()
    def num(key):
        used.add(key)
        return f'<span data-n="{esc(key)}">{esc(str(numbers[key]))}</span>'
    def model_stats(run, model, keys):
        def item(label, key):
            value = esc(label) + ' ' + num(f'{run}.{model}.{key}')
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
        links = '<ul>' + ''.join('<li>' + link(by_match[match], tick, f'{run}.reason.{ident}.moment.{i}', moment_labels(data, run, ident, match, tick)) + '</li>' for i, (match, tick) in enumerate(sorted(moments))) + '</ul>' if moments else '<p>No declared moment was observed.</p>'
        status = data['status'][(run, ident)]
        extra = ''
        if (run, ident) == ('v4', '1'):
            extra = f'<p>Early gold is sampled at tick {num("measure.early_tick")}. Games where Sol had the larger peak: {num("v4.sol_larger_army")} of {num("v4.games")}; Luna early gold at least {num("measure.gold_high")}: {num("v4.luna.gold_at_least_1200")} of {num("v4.luna.early_samples")}; Sol early gold at most {num("measure.gold_low")}: {num("v4.sol.gold_at_most_150")} of {num("v4.sol.early_samples")}.</p>'
        elif (run, ident) == ('v4', '2'):
            extra = ''.join(model_stats(run, model, [('home loss percentage', 'home_loss_percent'), ('field loss percentage', 'field_loss_percent'), ('arrival percentage', 'arrival_percent')]) for model in ('sol', 'luna'))
            extra += f'<p>Home losses as a share of each model’s losses: Sol {num("v4.sol.home_loss_percent")}% versus Luna {num("v4.luna.home_loss_percent")}%. Field shares: Sol {num("v4.sol.field_loss_percent")}% versus Luna {num("v4.luna.field_loss_percent")}%. Luna arrival median uses {num("v4.luna.arrivals")} games.</p>'
        elif (run, ident) == ('v4', '3'):
            no_hit_clause = ", including all moves in games with no hit" if all_numbers["v4.luna.hit_games"] < all_numbers["v4.games"] else ""
            extra = f'<p>Keep radius: {num("limit.radius")} units. Luna first hit within the keep radius: {num("v4.luna.first_hit_within_30")} of {num("v4.luna.hit_games")}; last observed beyond the radius among deaths: {num("v4.luna.dead_last_beyond_30")} of {num("v4.luna.lord_deaths")}. Luna lord moves before the first hit{no_hit_clause}: {num("v4.luna.lord_moves_before_hit")}; at or after it: {num("v4.luna.lord_moves_after_hit")}; total lord moves {num("v4.luna.lord_moves_total")}. Moves after a hit are consistent with a response, but do not establish cause.</p>'
        elif (run, ident) == ('v4', '4'):
            extra = ''.join(model_stats(run, model, [('assassins and horse archers recruit percentage', 'recruits.mercenaries.percent'), ('slave, archer and Arabian archer recruit percentage', 'recruits.trained.percent')]) for model in ('sol', 'luna'))
            no_ha = numbers['v4.wins.no_horse_archer.max']
            with_ha = numbers['v4.wins.horse_archer.min']
            if isinstance(no_ha, (int, float)) and isinstance(with_ha, (int, float)) and no_ha < with_ha:
                extra += '<p>Against: wins without horse archers ended earlier than wins with them, contradicting the fast-win reading.</p>'
            extra += f'<p>Recruit mix overlap is the sum, over unit types, of the smaller of the two recruit shares. Overlap percent: {num("v4.recruit_mix_overlap_percent")}. Sol wins without horse archers ({num("v4.wins.no_horse_archer.count")} games) ended between {num("v4.wins.no_horse_archer.min")} and {num("v4.wins.no_horse_archer.max")}; wins with horse archers ({num("v4.wins.horse_archer.count")} games) ended between {num("v4.wins.horse_archer.min")} and {num("v4.wins.horse_archer.max")}.</p>'
        elif (run, ident) == ('peace', '1'):
            extra = f'<p>Early means tick {num("measure.early_tick")}; little gold means at most {num("measure.gold_threshold")}. Trade gold is net: sales are positive and purchases negative, so many games can include buying even when median net trade is near {num("measure.zero")}.</p><p>For comparison, v4:</p>' + ''.join(model_stats('v4', model, [('recruit gold median', 'recruit_gold.median'), ('trade gold median', 'trade_gold.median'), ('games buying goods', 'bought_games'), ('economy buildings median', 'economy_buildings.median'), ('seats with little gold', 'gold_at_most_200')]) for model in ('sol', 'luna'))
            for model in ('sol', 'luna'):
                def gold_median(run):
                    value = num(f'{run}.{model}.recruit_gold.median')
                    sample = f'{run}.{model}.recruit_gold.n'
                    return value + (' (n=' + num(sample) + ')' if all_numbers[sample] < 3 else '')
                extra += f'<p>Against: {esc(model.title())} recruit gold median changed from {gold_median("v4")} to {gold_median("peace")}; recruits per game changed from {num(f"v4.{model}.recruits.per_game")} to {num(f"peace.{model}.recruits.per_game")}.</p>'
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
        verdict = esc(status)
        if (run, ident) == ('v4', '2'):
            verdict += f'; home loss shares: Sol {num("v4.sol.home_loss_percent")}% versus Luna {num("v4.luna.home_loss_percent")}%'
        return (f'<article data-reason="{ident}"><h3>Declared reason: {esc(heading)}</h3><p data-verdict>Verdict: {verdict}.</p>' +
                ''.join(model_stats(run, model, keys) for model in ('sol', 'luna')) + extra + links + '</article>')
    blocks = []
    blocks.append('<section data-question="v4"><h2>Why does Sol beat Luna on v4?</h2>')
    blocks.append(reason('v4','1','Sol spends its gold on an army at once; Luna keeps its gold', [('recruit gold median','recruit_gold.median'),('recruit gold minimum','recruit_gold.min'),('recruit gold maximum','recruit_gold.max'),('gold at the early snapshot median','gold_early.median'),('army peak median','army_peak.median')], 'army_peak_tick'))
    blocks.append(reason('v4','2',"The war is fought at Luna’s keep", [('games arriving','arrivals'),('arrival median tick','arrival.median'),('losses at home','losses.home'),('losses in the field','losses.field'),('losses at the enemy keep','losses.enemy keep')], 'arrived_at_enemy_keep'))
    blocks.append(reason('v4','3',"Luna’s lord is hit at its keep, runs, and is caught in the open", [('games with lord health loss','hit_games'),('first loss median tick','first_hit.median'),('lord move orders median','lord_moves.median')], 'lord_first_hit'))
    blocks.append(reason('v4','4','Sol buys fast mercenaries; Luna buys slaves and trains archers', [('assassins and horse archers recruited','recruits.mercenaries'),('slaves, archers and Arabian archers recruited','recruits.trained'),('all recruits','recruits.total')], 'army_peak_tick'))
    blocks.append(f'<p>Context: from the first seat Sol won {num("v4.sol_seat.1.decisive_wins")} of {num("v4.sol_seat.1.decisive_games")} decisive games; from the second seat {num("v4.sol_seat.2.decisive_wins")} of {num("v4.sol_seat.2.decisive_games")}. Luna attacked first in {num("v4.luna_attacks_first")} of {num("v4.games")} games; both first attacked on the same tick in {num("v4.attacks_same_tick")} games. Same-tick attacks occur in the same lockstep turn and are not counted as Luna attacking first.</p>')
    draw_pops = [num(f'v4.draw_luna_population.{i}') for i in range(sum(g['row']['winner'] is None and g['snapshots']['luna']['early'] is not None for g in data['games']['v4']))]
    populations = ', '.join(draw_pops) if draw_pops else 'not observed'
    cutoff_matches = ', '.join(esc(match) for match in data['draw_population_cutoff_matches']) or 'not observed'
    draw_claim = numbers['v4.draws_among_largest_luna_populations'] == numbers['v4.draws']
    prefix = '' if draw_claim else 'Declared context line did not hold: '
    blocks.append(f'<p>{prefix}At tick {num("measure.early_tick")}, {num("v4.draws_among_largest_luna_populations")} of {num("v4.draws")} draws were among Luna’s highest populations (draw populations: {populations}). The cutoff rank is the number of draws, {num("v4.draw_population_cutoff_rank")}; its population is {num("v4.draw_population_cutoff")}. Matches at the cutoff, including ties: {cutoff_matches}.</p>')
    blocks.append(f'</section><section data-question="peace"><h2>Why did the peace rule give draws and no enclosed keep?</h2><p>The peace cutoff is tick {num("measure.early_tick")}.</p>')
    blocks.append(reason('peace','1','Peace-time gold went into goods and buildings, not an army', [('recruit gold median','recruit_gold.median'),('trade gold median','trade_gold.median'),('games buying goods','bought_games'),('economy buildings median','economy_buildings.median'),('seats with little gold','gold_at_most_200')], 'army_peak_tick'))
    blocks.append(reason('peace','2','The armies were ranged trained units that died in the field and never reached a kill', [('ranged recruits','recruits.ranged'),('all recruits','recruits.total'),('field losses','losses.field'),('arrivals','arrivals'),('lord health loss games','hit_games')], 'arrived_at_enemy_keep'))
    blocks.append(reason('peace','3','Attacks came late, but time was not the binding limit', [('first attack earliest tick','first_attack.min'),('first attack latest tick','first_attack.max'),('earliest arrival tick','arrival.min'),('latest arrival tick','arrival.max')], 'arrived_at_enemy_keep'))
    blocks.append(reason('peace','4','No keep was enclosed because no ring was ordered', [('keeps enclosed at early snapshot','enclosed_early'),('keeps enclosed at end','enclosed_end'),('wall tiles minimum','wall_tiles.min'),('wall tiles maximum','wall_tiles.max'),('wall orders','build_orders.wall'),('gatehouse orders','build_orders.gatehouse'),('large gatehouse orders','build_orders.large_gatehouse'),('defence buildings median','defence_buildings.median')], 'army_peak_tick'))
    blocks.append(f'</section><section><h2>How a game goes</h2><p>Match IDs use &lt;seed&gt;-&lt;model&gt;-p{num("measure.first_seat")} to name the model in seat {num("measure.first_seat")}. First attacks at the same tick occur in the same lockstep turn.</p>')
    for run in ('v4', 'peace'):
        game = next((g for g in data['games'][run] if g['row']['match_id'] == data['picks'][run]), None)
        if game is None:
            blocks.append(f'<section data-timeline="{run}"><p>No game satisfies the declared typical-game rule.</p></section>')
            continue
        match = game['row']['match_id']
        facts = game['facts']
        blocks.append(f'<section data-timeline="{run}" data-match="{esc(match)}"><h3>{"v4" if run == "v4" else "Peace"} typical game: {esc(match)}</h3>')
        series = facts['series']
        last_tick = max(series['ticks'][-1], 1)
        economy = game['tel']['economy']
        panels = [('Population', {seat: [(tick, row[str(seat)]['population']) for tick, row in economy] for seat in (1, 2)}),
                  ('Gold', {seat: [(tick, row[str(seat)]['gold']) for tick, row in economy] for seat in (1, 2)}),
                  ('Army', {seat: list(zip(series['ticks'], series['soldiers'][seat])) for seat in (1, 2)}),
                  ('Lord health', {seat: list(zip(series['ticks'], series['lord'][seat])) for seat in (1, 2)})]
        paths = []
        for i, (label, values) in enumerate(panels):
            top = i * 150
            scale = max((v for points in values.values() for _, v in points), default=1) or 1
            paths.append(f'<text x="0" y="{top+16}">{label}</text>')
            scale_key = f'{run}.timeline.scale.{("population", "gold", "army", "lord")[i]}'
            used.add(scale_key)
            paths.append(f'<text x="55" y="{top+35}" data-n="{esc(scale_key)}">{esc(str(numbers[scale_key]))}</text>')
            for model, color in (('sol', '#1476ad'), ('luna', '#d45c36')):
                seat = game['players'][model]
                coords = ' '.join(f'{round(120+860*t/last_tick, 2)},{round(top+140-105*v/scale, 2)}' for t, v in values[seat])
                paths.append(f'<polyline fill="none" stroke="{color}" stroke-width="3" points="{coords}"/>')
        for model, color in (('sol', '#1476ad'), ('luna', '#d45c36')):
            f = facts['seats'][game['players'][model]]
            for field in ('first_attack_order', 'lord_first_hit'):
                if f[field] is not None:
                    x = round(120+860*f[field]/last_tick, 2)
                    paths.append(f'<line x1="{x}" x2="{x}" y1="20" y2="590" stroke="{color}" stroke-dasharray="5 6"/>')
        paths.append('<line x1="980" x2="980" y1="20" y2="590" stroke="currentColor"/>')
        blocks.append('<p>Sol is blue; Luna is orange. Dashed lines mark first attacks and first lord damage. The solid line marks the end.</p><svg viewBox="0 0 1000 600" role="img" aria-label="Population, gold, army and lord health over the game" style="width:100%;height:auto">' + ''.join(paths) + '</svg>')
        fields = [('economy', 'Economy at the latest sample at or before the early tick', ('population', 'gold')), ('army', 'Army at end', ('army',)), ('attack', 'First accepted attack', ('attack',)), ('damage', 'First lord health loss', ('hit',)), ('hp', 'Lord health at end', ('hp',))]
        for name, label, measures in fields:
            content = '; '.join(model.title() + ' ' + measure + ' ' + num(f'{run}.timeline.{model}.{measure}') for model in ('sol', 'luna') for measure in measures)
            if name == 'economy':
                label += ' (' + num('measure.early_tick') + ')'
            blocks.append(f'<div data-field="{name}">{label}: {content}</div>')
        blocks.append(f'<div data-field="end">End tick: {num(f"{run}.timeline.end")}</div>')
        for i, note in enumerate(timeline_notes(game)):
            text = note_excerpt(note['text'])
            blocks.append(f'<p>For {esc(", ".join(note["moment_labels"]))}: <q data-quote-match="{esc(match)}" data-quote-player="{note["player"]}" data-quote-turn="{note["turn"]}">{esc(text)}</q> — {esc(note["model"])}, turn {num(f"{run}.timeline.quote.{i}.turn")}, tick {num(f"{run}.timeline.quote.{i}.tick")}.</p>')
        blocks.append('</section>')
    blocks.append('</section><section><h2>Limits</h2>')
    blocks.append(f'<p data-limit="games">v4 has {num("v4.games")} games, seeds {num("v4.seeds.min")}–{num("v4.seeds.max")}; peace has {num("peace.games")} games, seeds {num("peace.seeds.min")}–{num("peace.seeds.max")}.</p>')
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
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Why the games ended as they did</title><style> :root{color-scheme:light dark;font:1rem/1.55 system-ui}body{max-width:70rem;margin:auto;padding:1rem}article,section{overflow-wrap:anywhere}article{border-block-start:1px solid;padding:1rem 0}a{color:light-dark(#144b88,#9bcaff)} </style></head><body><main><h1>Why the games ended as they did</h1>' + ''.join(blocks) + '</main><script id="why-data" type="application/json">' + payload + '</script></body></html>')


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
