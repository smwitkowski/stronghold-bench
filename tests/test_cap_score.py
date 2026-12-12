import gc
import json
import subprocess
import sys
import weakref
from pathlib import Path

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


@pytest.mark.parametrize('index', [0, -1])
@pytest.mark.parametrize('duplicate', [False, True])
def test_requires_exactly_one_start_and_end(index, duplicate):
    entries = episode()
    if duplicate:
        entries.append(entries[index])
    else:
        entries.pop(index)
    with pytest.raises(ValueError, match='expected one start and one match_end'):
        score_game(entries)


def test_latest_month_per_seat_in_log_order():
    entries = episode()
    entries[2].update(player=1, gold=99)
    entries[-1:-1] = [
        {'kind': 'event', 'type': 'month_end', 'player': 2, 'gold': 90},
        {'kind': 'event', 'type': 'month_end', 'tick': 70, 'army': 6, 'enemy_army': 4,
         'enemy_lords_alive': 1, 'gold': 20},
        {'kind': 'event', 'type': 'month_end', 'player': 2, 'army': 3, 'gold': 5},
        {'kind': 'event', 'type': 'month_end', 'player': 3, 'gold': 100},
    ]
    result = score_game(entries)
    assert result['vector']['army_month_tick'] == 70
    assert result['components']['army'] == pytest.approx(2 / 11)
    assert result['scoring_components']['army'] == pytest.approx(3 / 24)
    assert result['scoring_components']['economy'] == pytest.approx(15 / 40)


def test_vector_and_missing_health():
    result = score_game(episode())
    assert result['vector']['army_ratio'] == 3
    assert result['vector']['army_month_tick'] == 80
    assert result['vector']['lord_health_margin'] is None
    assert result['vector']['enemy_lord_damage_alerts'] == 1
    assert result['vector']['enemy_buildings_destroyed_alerts'] == 1
    assert result['cap_score'] == pytest.approx(.6 * (.45 / 16 + .20 * 6 / 27) / .9)
    assert 'final lord health and starting health' in result['missing']


def test_explicit_health_and_zero_army():
    entries = episode()
    entries[-1].update(health={'1': 90, '2': 40}, full_health={'1': 100, '2': 80})
    entries[2].update(army=0, enemy_army=0)
    result = score_game(entries)
    assert result['vector']['lord_health_margin'] == pytest.approx(.4)
    assert result['vector']['army_ratio'] is None
    assert result['components']['army'] == 0
    assert result['cap_score'] == pytest.approx(.6 * (.45 * (1.05 * .4 / .45)) / .9)


def test_not_capped_and_no_month():
    entries = episode()
    entries[-1]['tick'] = 99
    assert score_game(entries) is None
    entries[-1]['tick'] = 100
    entries[-1]['outcome']['reason'] = 'forfeit'
    assert score_game(entries) is None
    entries[-1]['outcome']['reason'] = 'tick cap'
    entries = [e for e in entries if e.get('type') != 'month_end']
    assert 'last month army counts' in score_game(entries)['missing']


def test_streamed_alerts_preserve_counts_without_retaining_texts():
    class Text(str):
        pass

    live = weakref.WeakValueDictionary()

    def entries():
        yield episode()[0]
        for i in range(21):
            player = 1 + i % 2
            for label in ('Own lord damaged', 'Own building destroyed', f'unused {i}'):
                text = Text(label)
                live[id(text)] = text
                yield {'kind': 'event', 'type': 'match_alert', 'player': player, 'text': text}
        # The loop may still reference the current text, not the whole stream.
        gc.collect()
        assert len(live) <= 1
        yield episode()[-1]

    vector = score_game(entries())['vector']
    assert vector['own_lord_damage_alerts'] == vector['own_buildings_destroyed_alerts'] == 11
    assert vector['enemy_lord_damage_alerts'] == vector['enemy_buildings_destroyed_alerts'] == 10


def test_capped_alert_errors_follow_log_validation_and_seat_order():
    entries = episode()
    entries[3]['text'] = []  # Seat 2 appears first in the stream.
    entries[5]['text'] = {}
    with pytest.raises(TypeError, match="unhashable type: 'dict'"):
        score_game(iter(entries))
    with pytest.raises(ValueError, match='expected one start and one match_end'):
        score_game(iter([*entries, entries[-1]]))


@pytest.mark.parametrize('filename,error', [('results.jsonl', TypeError), ('game.jsonl', AttributeError)])
def test_results_close_stream_on_malformed_row(tmp_path, monkeypatch, filename, error):
    (tmp_path / 'results.jsonl').write_text('{"match_id":"game"}')
    malformed = tmp_path / filename
    malformed.write_text('null')
    streams = []
    original_open = Path.open

    def track_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path == malformed:
            streams.append(stream)
        return stream

    monkeypatch.setattr(Path, 'open', track_open)
    # Keep the traceback alive so generator finalization cannot hide a leak.
    with pytest.raises(error) as caught:
        score_results(tmp_path)
    assert caught.value.__traceback__ is not None
    assert streams and all(stream.closed for stream in streams)


def test_results_validate_past_early_match_end(tmp_path):
    entries = episode()
    entries[3]['text'] = []  # Unusable legacy telemetry is irrelevant to a knockout.
    entries[-1].update(tick=25, outcome={'reason': 'lord dead', 'winner': 2})
    row = {'match_id': 'early', 'p1': 'bot', 'p2': 'cpu', 'outcome': entries[-1]['outcome']}
    (tmp_path / 'results.jsonl').write_text(json.dumps(row) + '\n')
    log = tmp_path / 'early.jsonl'
    log.write_text(''.join(json.dumps(e) + '\n' for e in entries))
    assert score_results(tmp_path)['games'][0]['match_score'] == pytest.approx(-.9875)

    with log.open('a') as stream:
        print(json.dumps(entries[-1]), file=stream)
    with pytest.raises(ValueError, match='expected one start and one match_end'):
        score_results(tmp_path)


def test_results_use_last_attempt_in_first_seen_order(tmp_path):
    entries = episode()
    for name in ('first', 'second'):
        (tmp_path / f'{name}.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in entries))
    finished = {'p1': 'bot', 'p2': 'cpu', 'outcome': entries[-1]['outcome']}
    rows = [
        {'match_id': 'first', 'status': 'budget_stopped'},
        {'match_id': 'second', **finished},
        {'match_id': 'superseded', **finished},  # No episode: the last attempt failed.
        {'match_id': 'first', **finished},
        {'match_id': 'superseded', 'status': 'error'},
    ]
    (tmp_path / 'results.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
    data = score_results(tmp_path)
    assert [game['match_id'] for game in data['games']] == ['first', 'second']
    assert [player['games'] for player in data['player_summary']] == [2, 2]


def test_results_and_cli(tmp_path):
    entries = episode()
    (tmp_path / 'game.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in entries))
    rows: list[dict[str, object]] = [
        {'match_id': 'game', 'p1': 'bot', 'p2': 'cpu', 'outcome': entries[-1]['outcome']},
        {'match_id': 'unfinished', 'status': 'unfinished', 'outcome': None},
    ]
    (tmp_path / 'results.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in rows))
    data = score_results(tmp_path)
    assert len(data['games']) == 1
    summary = {r['player']: r for r in data['player_summary']}
    assert summary['bot']['mean_cap_score'] == -summary['cpu']['mean_cap_score']
    output = subprocess.check_output([sys.executable, '-m', 'eval.cap_score', str(tmp_path)], text=True)
    assert output == json.dumps(data, indent=2, allow_nan=False) + '\n'
    rows[0]['outcome'] = {'reason': 'tick cap', 'winner': 1}
    (tmp_path / 'results.jsonl').write_text(json.dumps(rows[0]) + '\n')
    with pytest.raises(ValueError, match='outcomes differ'):
        score_results(tmp_path)


def test_cli_prints_nothing_on_nonfinite_summary(monkeypatch, capsys):
    from eval import cap_score

    report = {'games': [{'match_id': 'game'}], 'player_summary': [{'mean_match_score': float('nan')}]}
    monkeypatch.setattr(cap_score, 'score_results', lambda directory: report)
    with pytest.raises(ValueError, match='Out of range float'):
        cap_score.main(['.'])
    assert capsys.readouterr().out == ''


def test_summary_formula_and_outcome_bands():
    p1 = {'lord_hp': 90, 'lord_max_hp': 100, 'army_gold': 300, 'siege_gold': 100,
          'kill_points': 10, 'fort_gold': 500, 'fort_damage_taken': 20, 'enclosed': True,
          'was_enclosed': True, 'gold': 500, 'stock_sell_gold': 300, 'tax_net': 20,
          'food_delivered': 10, 'population': 20, 'popularity': 75}
    p2 = dict(p1, lord_hp=40, army_gold=100, siege_gold=0, kill_points=2,
              fort_damage_taken=100, enclosed=False, gold=100, stock_sell_gold=0,
              tax_net=0, food_delivered=0, population=10, popularity=40)
    e = episode()
    e[-1]['summary'] = {'1': p1, '2': p2}
    a1, a2 = 8*10 + 1.5*100 + 250, 8*2 + 1.5*20
    econ1, econ2 = 20+30+100+200, 25
    b = .45*(1.05*.5/.55) + .25*((a1-a2)/(a1+a2+800)) + .20*(200/1000) + .10*((econ1-econ2)/(econ1+econ2+500))
    for winner, expected in [(1, .725+.225*b), (2, -.725+.225*b), (None, .6*b)]:
        e[-1]['outcome']['winner'] = winner
        r = score_game(e)
        assert r['balance'] == pytest.approx(b)
        assert r['cap_score'] == pytest.approx(expected)
        assert r['match_score'] == r['cap_score']


def test_knockouts_and_double_death():
    e = episode()
    e[-1]['tick'] = 25
    e[-1]['outcome'] = {'reason': 'lord dead', 'winner': 1}
    r = score_game(e)
    assert r['cap_score'] is None
    assert r['match_score'] == pytest.approx(.9875)
    e[-1]['outcome']['winner'] = 2
    assert score_game(e)['match_score'] == pytest.approx(-.9875)
    e[-1]['outcome'] = {'reason': 'both lords dead', 'winner': None}
    assert score_game(e)['match_score'] == 0


def test_legacy_uses_damage_not_destroyed_and_excludes_lord():
    e = episode()
    e[2]['enemy_lords_alive'] = 1
    e.insert(-1, {'kind': 'event', 'type': 'match_alert', 'player': 2, 'text': 'Own building damaged'})
    c = score_game(e)['scoring_components']
    assert c['attrition'] == pytest.approx(1/16)
    assert c['army'] == pytest.approx(7/26)
