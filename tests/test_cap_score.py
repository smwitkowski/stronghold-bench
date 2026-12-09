import json
import subprocess
import sys

import pytest

from eval.cap_score import score_game, score_results


def episode():
    return [
        {'kind': 'start', 'tick_budget': 100},
        {'kind': 'event', 'type': 'month_end', 'tick': 40, 'army': 4, 'enemy_army': 2},
        {'kind': 'event', 'type': 'month_end', 'tick': 80, 'army': 9, 'enemy_army': 3},
        {'kind': 'event', 'type': 'match_alert', 'player': 2, 'text': 'Own lord damaged'},
        {'kind': 'event', 'type': 'match_alert', 'player': 2, 'text': 'Own building destroyed'},
        {'kind': 'event', 'type': 'match_alert', 'player': 1, 'text': 'Own building destroyed'},
        {'kind': 'match_end', 'tick': 100, 'outcome': {'reason': 'lord health', 'winner': None}},
    ]


def test_vector_and_missing_health():
    result = score_game(episode())
    assert result['vector']['army_ratio'] == 3
    assert result['vector']['army_month_tick'] == 80
    assert result['vector']['lord_health_margin'] is None
    assert result['vector']['enemy_lord_damage_alerts'] == 1
    assert result['vector']['enemy_buildings_destroyed_alerts'] == 1
    assert result['cap_score'] == pytest.approx((0.5 + 0 + 6 / 13) / 3)
    assert 'final lord health and starting health' in result['missing']


def test_explicit_health_and_zero_army():
    entries = episode()
    entries[-1].update(health={'1': 90, '2': 40}, full_health={'1': 100, '2': 80})
    entries[2].update(army=0, enemy_army=0)
    result = score_game(entries)
    assert result['vector']['lord_health_margin'] == pytest.approx(.4)
    assert result['vector']['army_ratio'] is None
    assert result['components']['army'] == 0
    assert result['cap_score'] == pytest.approx((.4 + .5) / 4)


def test_not_capped_and_no_month():
    entries = episode()
    entries[-1]['tick'] = 99
    assert score_game(entries) is None
    entries[-1]['tick'] = 100
    entries[-1]['outcome']['reason'] = 'lord dead'
    assert score_game(entries) is None
    entries[-1]['outcome']['reason'] = 'tick cap'
    entries = [e for e in entries if e.get('type') != 'month_end']
    assert 'last month army counts' in score_game(entries)['missing']


def test_results_and_cli(tmp_path):
    entries = episode()
    (tmp_path / 'game.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in entries))
    rows = [{'match_id': 'game', 'p1': 'bot', 'p2': 'cpu', 'outcome': entries[-1]['outcome']},
            {'match_id': 'unfinished', 'status': 'unfinished', 'outcome': None}]
    (tmp_path / 'results.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in rows))
    data = score_results(tmp_path)
    assert len(data['games']) == 1
    summary = {r['player']: r for r in data['player_summary']}
    assert summary['bot']['mean_cap_score'] == -summary['cpu']['mean_cap_score']
    output = subprocess.check_output([sys.executable, '-m', 'eval.cap_score', str(tmp_path)], text=True)
    assert json.loads(output) == data
    rows[0]['outcome'] = {'reason': 'tick cap', 'winner': 1}
    (tmp_path / 'results.jsonl').write_text(json.dumps(rows[0]) + '\n')
    with pytest.raises(ValueError, match='outcomes differ'):
        score_results(tmp_path)
