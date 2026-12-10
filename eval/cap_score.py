"""Offline descriptive cap scores; these do not change match outcomes or ratings.

From seat 1's perspective, average the available components: lord health fraction
margin, (enemy lord-damage alerts - own alerts)/(their sum + 1), the same
contrast for building-destroyed alerts, and (army - enemy_army)/(their sum + 1).
Each component lies in [-1, 1]. Missing components are omitted, not zero-filled.
Seat 2 gets the negative score. Alerts are observation events, not damage amounts
or exact building counts; one building alert can cover multiple destructions.
Month-end is a snapshot and can precede the cap. These heuristic weights are not
calibrated and games with different missing signals are not strictly comparable.
A zero alert count means none were recorded, not proof that no damage occurred:
logs do not attest that alert observations were enabled or complete. Enemy
building counts in month_end are stock snapshots, not cumulative destruction.
Logs are read without HMAC authentication: verify them separately with the key.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from .verify import read_log
from .ratings import _latest_matches


def score_game(entries):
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


def score_results(results_dir):
    """Read a league results directory and return scored games and player summary."""
    directory = Path(results_dir)
    games, values = [], defaultdict(list)
    for row in _latest_matches(read_log(directory / 'results.jsonl')):
        if row.get('status') in ('unfinished', 'budget_stopped', 'error') or row.get('error'):
            continue
        outcome = row.get('outcome') or {}
        if outcome.get('reason') not in ('lord health', 'tick cap'):
            continue
        match_id = row['match_id']
        path = directory / (match_id + '.jsonl')
        entries = read_log(path)
        result = score_game(entries)
        if result is None:
            continue
        if outcome != next(e['outcome'] for e in entries if e.get('kind') == 'match_end'):
            raise ValueError(f'{match_id}: result and log outcomes differ')
        games.append({'match_id': match_id, 'p1': row['p1'], 'p2': row['p2'], **result})
        values[row['p1']].append(result['cap_score'])
        values[row['p2']].append(-result['cap_score'])
    summary = [{'player': name, 'games': len(scores), 'mean_cap_score': sum(scores) / len(scores)}
               for name, scores in sorted(values.items())]
    return {'games': games, 'player_summary': summary}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results_dir', type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(score_results(args.results_dir), indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
