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
