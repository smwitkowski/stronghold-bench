"""Offline match and tick-cap scores from seat 1's perspective.

Scores use final per-seat summary telemetry when present, and approximate legacy
logs with observed damage alerts and month-end snapshots otherwise. Legacy
signals are incomplete, may predate the cap, and are not directly comparable
to summary scores. These descriptive scores do not affect match outcomes or
ratings. Logs are read without HMAC authentication; verify them separately.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from .verify import read_log
from .ratings import _latest_matches


def _legacy_details(entries):
    """Return a seat-1 vector and score for a finished tick-capped game, or None.

    Health fractions require health and full_health keyed by seat in the
    match_end outcome (or its mirrored top-level fields).
    Unlabelled month_end events are the game's seat-1 observations.
    """
    starts = [e for e in entries if e.get('kind') == 'start']
    ends = [e for e in entries if e.get('kind') == 'match_end']
    if len(starts) != 1 or len(ends) != 1:
        raise ValueError('expected one start and one match_end')
    start, end = starts[0], ends[0]
    outcome = end.get('outcome') or {}
    budget = start.get('tick_budget')
    if (outcome.get('reason') not in ('lord health', 'tick cap') or
            not isinstance(budget, (int, float)) or end.get('tick', -1) < budget):
        return None
    alerts = {1: defaultdict(int), 2: defaultdict(int)}
    months = []
    for e in entries:
        if e.get('kind') != 'event':
            continue
        if e.get('type') == 'match_alert' and e.get('player') in (1, 2):
            alerts[e['player']][e.get('text')] += 1
        if e.get('type') == 'month_end' and e.get('player') in (None, 1):
            months.append(e)
    def contrast(a, b):
        return (a - b) / (a + b + 1)
    enemy_lord = alerts[2]['Own lord damaged']
    own_lord = alerts[1]['Own lord damaged']
    enemy_buildings = alerts[2]['Own building destroyed']
    own_buildings = alerts[1]['Own building destroyed']
    vector = {'lord_health_margin': None, 'enemy_lord_damage_alerts': enemy_lord,
              'own_lord_damage_alerts': own_lord,
              'enemy_buildings_destroyed_alerts': enemy_buildings,
              'own_buildings_destroyed_alerts': own_buildings,
              'army': None, 'enemy_army': None, 'army_ratio': None,
              'army_month_tick': None}
    components = {'lord_damage_alerts': contrast(enemy_lord, own_lord),
                  'building_destroyed_alerts': contrast(enemy_buildings, own_buildings)}
    health = outcome.get('health', end.get('health'))
    full = outcome.get('full_health', end.get('full_health'))
    if isinstance(health, dict) and isinstance(full, dict):
        try:
            h1, h2 = (health[str(i)] / full[str(i)] for i in (1, 2))
            if 0 <= h1 <= 1 and 0 <= h2 <= 1:
                vector['lord_health_margin'] = h1 - h2
                components['lord_health_margin'] = h1 - h2
        except (KeyError, TypeError, ZeroDivisionError):
            pass
    if months:
        month = months[-1]
        a, b = month.get('army'), month.get('enemy_army')
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a >= 0 and b >= 0:
            vector.update(army=a, enemy_army=b, army_ratio=a / b if b else None,
                          army_month_tick=month.get('tick'))
            components['army'] = contrast(a, b)
    return {'vector': vector, 'components': components,
            'cap_score': sum(components.values()) / len(components),
            'missing': (['final lord health and starting health'] if vector['lord_health_margin'] is None else []) +
                       (['last month army counts'] if vector['army'] is None else []) +
                       (['army ratio undefined: enemy army is zero'] if vector['army'] is not None and vector['enemy_army'] == 0 else [])}


def _contrast(a, b, tau):
    return (a - b) / (a + b + tau)


def _summary_components(summary):
    p1, p2 = summary['1'], summary['2']
    def hp(p):
        return p['lord_hp'] / p['lord_max_hp'] if p['lord_max_hp'] else 0
    dh = hp(p1) - hp(p2)
    lord = 1.05 * dh / (abs(dh) + .05)
    def attack(p, enemy):
        return (8 * p['kill_points'] + 1.5 * enemy['fort_damage_taken'] +
                250 * bool(enemy['was_enclosed'] and not enemy['enclosed']))
    def economy(p):
        happiness = max(0, min(1, (p['popularity'] - 40) / 35))
        return (p['tax_net'] + 3 * p['food_delivered'] + 5 * p['population'] * happiness +
                .25 * min(p['gold'] + p['stock_sell_gold'], 1200))
    return {'lord': lord, 'attrition': _contrast(attack(p1, p2), attack(p2, p1), 800),
            'army': _contrast(p1['army_gold'], p2['army_gold'], 600),
            'economy': _contrast(economy(p1), economy(p2), 500)}


def _legacy_components(entries, details):
    vector = details['vector']
    alerts = {1: defaultdict(int), 2: defaultdict(int)}
    months = {}
    for e in entries:
        if e.get('kind') != 'event':
            continue
        player = e.get('player')
        if e.get('type') == 'match_alert' and player in (1, 2):
            alerts[player][e.get('text')] += 1
        if e.get('type') == 'month_end' and player in (None, 1, 2):
            months[player or 1] = e
    lord = vector['lord_health_margin']
    if lord is None:
        lord = _contrast(alerts[2]['Own lord damaged'], alerts[1]['Own lord damaged'], 15)
    else:
        lord = 1.05 * lord / (abs(lord) + .05)
    components = {'lord': lord, 'attrition': _contrast(alerts[2]['Own building damaged'], alerts[1]['Own building damaged'], 15)}
    m = months.get(1, {})
    a, b = m.get('army'), m.get('enemy_army')
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a >= 0 and b >= 0:
        components['army'] = _contrast(a, max(0, b - m.get('enemy_lords_alive', 0)), 15)
    m2 = months.get(2, {})
    econ = [_contrast(m[k], m2[k], 15) for k in ('population', 'popularity', 'gold')
            if isinstance(m.get(k), (int, float)) and isinstance(m2.get(k), (int, float)) and m[k] >= 0 and m2[k] >= 0]
    if econ:
        components['economy'] = sum(econ) / len(econ)
    return components


def score_game(entries):
    """Score a completed match from seat 1; cap_score is absent for early endings."""
    starts = [e for e in entries if e.get('kind') == 'start']
    ends = [e for e in entries if e.get('kind') == 'match_end']
    if len(starts) != 1 or len(ends) != 1:
        raise ValueError('expected one start and one match_end')
    start, end = starts[0], ends[0]
    outcome = end.get('outcome') or {}
    budget, tick = start.get('tick_budget'), end.get('tick')
    if not isinstance(budget, (int, float)) or budget <= 0 or not isinstance(tick, (int, float)):
        return None
    capped = outcome.get('reason') in ('lord health', 'tick cap') and tick >= budget
    if not capped:
        if outcome.get('reason') == 'both lords dead':
            match = 0.0
        elif outcome.get('reason') in ('lord health', 'lord dead') and outcome.get('winner') in (1, 2):
            match = (1 if outcome['winner'] == 1 else -1) * (.95 + .05 * max(0, min(1, 1 - tick / budget)))
        else:
            return None
        return {'vector': None, 'components': {}, 'cap_score': None, 'match_score': match, 'missing': []}
    details = _legacy_details(entries)
    summary = end.get('summary')
    if summary is not None:
        components = _summary_components(summary)
        source = 'summary'
    else:
        components = _legacy_components(entries, details)
        source = 'legacy'
    weights = {'lord': .45, 'attrition': .25, 'army': .20, 'economy': .10}
    balance = sum(weights[k] * v for k, v in components.items()) / sum(weights[k] for k in components)
    winner = outcome.get('winner')
    score = (.725 if winner == 1 else -.725 if winner == 2 else 0) + (.225 if winner in (1, 2) else .6) * balance
    details.update(cap_score=score, match_score=score, balance=balance, scoring_components=components, scoring_source=source)
    return details


def score_results(results_dir):
    """Read a league results directory and return scored games and player summary."""
    directory = Path(results_dir)
    games, cap_values, match_values = [], defaultdict(list), defaultdict(list)
    for row in _latest_matches(read_log(directory / 'results.jsonl')):
        if row.get('status') in ('unfinished', 'budget_stopped', 'error') or row.get('error'):
            continue
        match_id = row['match_id']
        entries = read_log(directory / (match_id + '.jsonl'))
        result = score_game(entries)
        if result is None:
            continue
        if (row.get('outcome') or {}) != next(e['outcome'] for e in entries if e.get('kind') == 'match_end'):
            raise ValueError(f'{match_id}: result and log outcomes differ')
        games.append({'match_id': match_id, 'p1': row['p1'], 'p2': row['p2'], **result})
        for player, sign in ((row['p1'], 1), (row['p2'], -1)):
            match_values[player].append(sign * result['match_score'])
            if result['cap_score'] is not None:
                cap_values[player].append(sign * result['cap_score'])
    summary = [{'player': name, 'games': len(scores),
                'mean_cap_score': (sum(cap_values[name]) / len(cap_values[name]) if cap_values[name] else None),
                'mean_match_score': sum(scores) / len(scores)}
               for name, scores in sorted(match_values.items())]
    return {'games': games, 'player_summary': summary}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results_dir', type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(score_results(args.results_dir), indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
