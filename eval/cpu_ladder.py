"""Schedule fixed-seat CPU games. Prints the schedule unless --run is given."""
import argparse
import json
from urllib.parse import quote

LORDS = ('rat', 'snake', 'pig', 'saladin', 'wolf', 'caliph')
DEFAULT_LORDS = ('rat', 'saladin', 'wolf')
SCENARIOS = {lord: f'cpu-{lord}' for lord in LORDS}
SCENARIOS.update(saladin='cpu-saladin-arnon', wolf='cpu-wolf-height')


def schedule(players, seeds, lords=DEFAULT_LORDS):
    return list(_iter_schedule(players, seeds, lords))


def _iter_schedule(players, seeds, lords):
    if any(seed < 1 for seed in seeds) or any(lord not in LORDS for lord in lords):
        raise ValueError('expected positive seeds and supported lords')
    if any(len(set(values)) != len(values) for values in (players, seeds, lords)):
        raise ValueError('duplicate player, seed or lord')
    if len(seeds) == 0 or len(lords) == 0:
        return iter(())
    encoded_players = [(player, quote(player, safe='')) for player in players]
    return (
        {
            'match_id': f'{encoded}-vs-{SCENARIOS[lord]}-s{seed}',
            'p1': player,
            'p2': 'cpu',
            'scenario': SCENARIOS[lord],
            'seed': seed,
        }
        for seed in seeds
        for lord in lords
        for player, encoded in encoded_players
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--players', nargs='+', default=['rush'])
    parser.add_argument('--seeds', type=int, nargs='+', default=[1])
    parser.add_argument('--lords', choices=LORDS, nargs='+', default=DEFAULT_LORDS)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--output')
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--budget', type=float, default=0)
    parser.add_argument('--prices', default='{}',
                        help='JSON mapping model to [input, output] USD per million tokens')
    parser.add_argument('--max-seconds', type=float, default=None)
    parser.add_argument('--max-output-tokens', type=int, default=12288)
    parser.add_argument('--max-input-tokens', type=int, default=114688)
    parser.add_argument('--timeout', type=float, default=180.0)
    parser.add_argument('--continue-on-error', action='store_true',
                        help='Record per-match exceptions as error rows instead of aborting')
    args = parser.parse_args(argv)
    if not args.run:
        for row in _iter_schedule(args.players, args.seeds, args.lords):
            print(json.dumps(row))
        return
    rows = schedule(args.players, args.seeds, args.lords)
    if not args.output:
        parser.error('--run requires --output')
    from .league import run_league, run_match
    extra = {'continue_on_error': True} if args.continue_on_error else {}
    if args.max_seconds is not None:
        extra['max_seconds'] = args.max_seconds
    run_league(rows, args.output, run_match, jobs=args.jobs,
               budget=args.budget, prices=json.loads(args.prices),
               max_output_tokens=args.max_output_tokens,
               max_input_tokens=args.max_input_tokens,
               timeout=args.timeout, **extra)


if __name__ == '__main__':
    main()
