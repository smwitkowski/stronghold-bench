"""Offline checks for the league schedule and sampler."""
from collections import Counter
from itertools import combinations
from mvm_league import POLICY_NAMES, load_schedule, replay_environment
from mvm_league_sampler import LeagueSampler

def draw(sampler, n):
    return Counter((row['category'], row['opponent']) for row in (sampler.sample() for _ in range(n)))

def main():
    snapshots = [('low', .1), ('middle', .5), ('high', .9)]
    sampler = LeagueSampler('current', snapshots, ['rat', 'wolf'], ['exploit'], seed=7)
    counts = draw(sampler, 20000)
    for category, expected in zip(('self', 'snapshots', 'lords', 'exploiters'), (.35, .25, .25, .15)):
        actual = sum(n for (c, _), n in counts.items() if c == category) / 20000
        assert abs(actual - expected) < .02, (category, actual)
    assert counts['snapshots', 'low'] > counts['snapshots', 'middle'] > counts['snapshots', 'high']
    print('default categories and PFSP PASS')
    counts = draw(LeagueSampler('current', snapshots, ['rat'], ['exploit'], (50,50,0,0), seed=4), 20000)
    assert abs(counts['self', 'current'] / 20000 - .5) < .02
    assert sum(n for (c, _), n in counts.items() if c in ('lords','exploiters')) == 0
    print('custom weights PASS')
    counts = draw(LeagueSampler(None, [('a', .5), ('b', .5), ('c', .5)], [], [], (0,1,0,0), seed=3), 20000)
    assert all(abs(counts['snapshots', name] / 20000 - 1/3) < .02 for name in ('a','b','c'))
    print('equal win rate counterfactual PASS')
    rows = load_schedule('m2')
    assert len(rows) == 40 and len({r['match_id'] for r in rows}) == 40
    for a, b in combinations(POLICY_NAMES, 2):
        for seed in (1,2):
            pair = [r for r in rows if r['seed'] == seed and {r['p1'], r['p2']} == {a,b}]
            assert len(pair) == 2 and {r['p1'] for r in pair} == {a,b} and len({r['unit_id'] for r in pair}) == 1
    print('m2 schedule PASS')
    current = {'BENCH_IMAGE': 'different', 'BENCH_DRAW_EVERY': '9', 'BENCH_NO_CHARGE': '1'}
    row = {'image': 'original', 'replay_env': {'BENCH_DRAW_EVERY': '2', 'BENCH_NO_CHARGE': None}}
    env = replay_environment(row, current)
    assert env['BENCH_IMAGE'] == 'original' and env['BENCH_DRAW_EVERY'] == '2'
    assert 'BENCH_NO_CHARGE' not in env and current['BENCH_NO_CHARGE'] == '1'
    assert replay_environment(row, current, 'override')['BENCH_IMAGE'] == 'override'
    print('replay environment PASS')
    print('MVM-LEAGUE-CHECK PASS')

if __name__ == '__main__':
    main()
