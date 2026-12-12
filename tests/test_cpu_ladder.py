import json
from unittest.mock import patch

import pytest

from eval import cpu_ladder


def test_schedule_escapes_each_player_once_and_preserves_match_order():
    players = ['llm:team/a b', 'rush']
    with patch.object(cpu_ladder, 'quote', wraps=cpu_ladder.quote) as quote:
        rows = cpu_ladder.schedule(players, [3, 1], ['wolf', 'rat'])

    assert [row['p1'] for row in rows] == players * 4
    assert [row['match_id'] for row in rows] == [
        f'{name}-vs-{scenario}-s{seed}'
        for seed in (3, 1)
        for scenario in ('cpu-wolf-height', 'cpu-rat')
        for name in ('llm%3Ateam%2Fa%20b', 'rush')
    ]
    assert quote.call_count == len(players)


def test_empty_schedule_validates_inputs_without_encoding_players():
    with patch.object(cpu_ladder, 'quote') as quote:
        assert cpu_ladder.schedule(['rush'], []) == []
        assert cpu_ladder.schedule(['rush'], [1], []) == []
        with pytest.raises(ValueError, match='duplicate'):
            cpu_ladder.schedule(['rush', 'rush'], [])
        quote.assert_not_called()


def test_dry_run_streams_the_same_json_lines_as_the_public_schedule(capsys):
    players = ['llm:team/a b', 'rush']
    rows = cpu_ladder.schedule(players, [3, 1], ['wolf', 'rat'])
    assert isinstance(rows, list)

    cpu_ladder.main(['--players', *players, '--seeds', '3', '1', '--lords', 'wolf', 'rat'])

    assert capsys.readouterr().out == ''.join(json.dumps(row) + '\n' for row in rows)


def test_dry_run_prints_before_requesting_the_next_row(capsys):
    def rows():
        yield {'seed': 1}
        assert capsys.readouterr().out == '{"seed": 1}\n'
        yield {'seed': 2}

    with patch.object(cpu_ladder, '_iter_schedule', return_value=rows()):
        cpu_ladder.main([])
    assert capsys.readouterr().out == '{"seed": 2}\n'


def test_dry_run_rejects_duplicate_seeds_before_printing(capsys):
    with pytest.raises(ValueError, match='duplicate'):
        cpu_ladder.main(['--seeds', '1', '2', '1'])
    assert capsys.readouterr().out == ''


def test_run_leaves_schedule_consumption_to_league(tmp_path):
    expected = cpu_ladder.schedule(['rush'], [2, 1])
    with patch('eval.league.run_league') as run_league:
        def rows():
            assert run_league.called, 'schedule materialized before resume filtering'
            yield from expected

        with patch.object(cpu_ladder, '_iter_schedule', return_value=rows()):
            cpu_ladder.main(['--run', '--output', str(tmp_path), '--seeds', '2', '1'])
        assert list(run_league.call_args.args[0]) == expected


def test_run_validates_schedule_before_calling_league(tmp_path):
    output = tmp_path / 'league'
    with patch('eval.league.run_league') as run_league:
        with pytest.raises(ValueError, match='duplicate'):
            cpu_ladder.main(['--run', '--output', str(output), '--seeds', '1', '1'])
        run_league.assert_not_called()
