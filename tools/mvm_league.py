"""Run, verify, replay and rate a reproducible model-vs-model league."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import hmac
import itertools
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk"))
import mvm_replay
from mvm_league_sampler import LeagueSampler, DEFAULT_WEIGHTS

POLICY_NAMES = ("nop", "turtle", "economy", "rush")  # the M2 league's policies (schedule m2, the sampler's weights)
EXTRA_POLICIES = ("castle", "castle2", "siege", "assault", "ranged_rush", "castle_assault", "castle_assault2", "rush2", "rush3", "rush3_g0", "rush3_g16")  # additional policies; in schedule files only

def known_policy(name):
    """A scripted policy, or llm:<model id> (tools/mvm_llm_bot.py)."""
    return name in POLICY_NAMES + EXTRA_POLICIES or (name.startswith('llm:') and len(name) > 4)

def make_bot(name, player):
    import mvm_bots
    if name.startswith('llm:'):
        from mvm_llm_bot import LLMBot
        return LLMBot(player, name[4:])
    return mvm_bots.POLICIES[name](player)

FORBIDDEN = {"sc", "rg", "peek8", "g5walls"}

def schedule_m2():
    rows = []
    for a, b in itertools.combinations(POLICY_NAMES, 2):
        for seed in (1, 2):
            unit = f"{a}-vs-{b}-s{seed}"
            for p1, p2 in ((a, b), (b, a)):
                rows.append(dict(match_id=f"{unit}-{p1}-p1", unit_id=unit, seed=seed,
                                 scenario="mvm-rush-v1", p1=p1, p2=p2))
    for policy in POLICY_NAMES:
        for lord in ("rat", "wolf"):
            for seed in (1, 2):
                unit = f"{policy}-vs-lord-{lord}-s{seed}"
                rows.append(dict(match_id=unit, unit_id=unit, seed=seed,
                                 scenario=f"mvm-rush-v1-{lord}", p1=policy, p2=f"lord:{lord}"))
    return rows

def load_schedule(value):
    if value == "m2":
        return schedule_m2()
    data = json.loads(Path(value).read_text())
    if not isinstance(data, list):
        raise ValueError("schedule must be a JSON array")
    seen = set()
    for row in data:
        if not isinstance(row, dict) or not all(k in row for k in ("match_id", "unit_id", "seed", "scenario", "p1", "p2")):
            raise ValueError("schedule row lacks required fields")
        if any(not isinstance(row[k], str) or not row[k] for k in ("match_id", "unit_id", "scenario", "p1", "p2")) or not isinstance(row['seed'], int):
            raise ValueError("invalid schedule field")
        if not all(c.isalnum() or c in '-_.' for c in row['match_id']) or row['match_id'] in ('.', '..') or row['match_id'] in seen:
            raise ValueError("invalid or duplicate match_id")
        if not known_policy(row['p1']) or (not known_policy(row['p2']) and row['p2'] not in {f'lord:{x}' for x in ('rat','pig','snake','wolf','caliph','saladin')}):
            raise ValueError("unknown policy or lord")
        seen.add(row['match_id'])
    return data

def _tokens(key, env):
    return {p: env.get(f"BENCH_P{p}_TOKEN") or hmac.new(key.encode(), f"mvm-player-{p}".encode(), hashlib.sha256).hexdigest() for p in (1, 2)}

class DockerLauncher:
    """Launch and remove only containers successfully created by this instance."""
    def __init__(self, prefix):
        if not prefix or prefix in FORBIDDEN or any(not (c.isalnum() or c in '-_.') for c in prefix):
            raise ValueError("invalid or protected container prefix")
        self.prefix = prefix
        self.owned = set()

    def start(self, scenario, seed, key, env):
        name = self.prefix + '-' + secrets.token_hex(6)
        from mvm_container import start_container
        cmd = ['-e', f'SCENARIO={scenario}', '-e', f'BENCH_LOG_KEY={key}', '-e', f'SEED={seed}']
        for k in ('BENCH_DRAW_EVERY', 'BENCH_NO_CHARGE', 'BENCH_P1_TOKEN', 'BENCH_P2_TOKEN', 'BENCH_TURN_TIMEOUT', 'BENCH_MVM_DIAGNOSTICS'):
            if k in env:
                cmd += ['-e', f'{k}={env[k]}']
        cmd.append(env.get('BENCH_IMAGE', 'crusader-base:1.41'))
        cid = start_container(name, cmd)
        if not cid:
            raise RuntimeError('docker run returned no container ID')
        self.owned.add(cid)
        try:
            port = subprocess.run(['docker', 'port', cid, '8000'], check=True, capture_output=True, text=True).stdout.split()[0]
            url = 'http://' + port
            deadline = time.monotonic() + 240
            while True:
                try:
                    with urllib.request.urlopen(url + '/health', timeout=2) as response:
                        if response.status == 200:
                            break
                except (OSError, urllib.error.URLError):
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError('bridge health timed out')
                time.sleep(1)
            return url, _tokens(key, env), cid
        except BaseException:
            self.stop(cid)
            raise

    def log(self, handle):
        if handle not in self.owned:
            raise ValueError('container not owned by launcher')
        out = subprocess.run(['docker', 'exec', handle, 'cat', '/var/lib/bench/log.jsonl'], check=True, capture_output=True, text=True).stdout
        return [json.loads(line) for line in out.splitlines()]

    def stop(self, handle):
        if handle not in self.owned:
            raise ValueError('container not owned by launcher')
        subprocess.run(['docker', 'rm', '-f', handle], check=True, capture_output=True, text=True)
        self.owned.remove(handle)

def _players(url, tokens, ai):
    from crusader import Game
    return {p: Game.connect(url, token=tokens[p]) for p in ((1,) if ai else (1, 2))}

def _end(players):
    if len(players) == 1:
        return {1: players[1].end_turn()}
    with ThreadPoolExecutor(max_workers=2) as executor:
        calls = {p: executor.submit(game.end_turn) for p, game in players.items()}
        return {p: call.result() for p, call in calls.items()}

def play_match(row, launcher, key, env):
    import mvm_bots
    ai = row['p2'].startswith('lord:')
    handle = None
    try:
        match_env = dict(env)
        if any(name in ('castle2', 'castle_assault', 'castle_assault2') for name in (row['p1'], row['p2'])):
            match_env['BENCH_MVM_DIAGNOSTICS'] = '1'
        url, tokens, handle = launcher.start(row['scenario'], row['seed'], key, match_env)
        players = _players(url, tokens, ai)
        bots = {p: make_bot(row[f'p{p}'], p) for p in players}
        for bot in bots.values():
            bot.match_id = row['match_id']  # the LLM seat's trace names the match
        for _ in range(14401):
            for p, bot in bots.items():
                bot.step(players[p])
            result = _end(players)
            for p, bot in bots.items():
                bot.resolved(result[p])
            outcome = result[1].get('match_over')
            if outcome:
                if outcome.get('error') or any(v.get('match_over') != outcome for v in result.values()):
                    raise RuntimeError(f'invalid or inconsistent outcome: {result}')
                break
        else:
            raise RuntimeError('match exceeded 14401 slices')
        entries = launcher.log(handle)
        mvm_replay.verify(entries, key.encode())
        slices = mvm_replay.slices(entries)
        if slices[-1]['match_over'] != outcome:
            raise ValueError('signed log outcome differs from match')
        acceptance = {str(p): (bot.accepted / (bot.accepted + bot.refused) if bot.accepted + bot.refused else None) for p, bot in bots.items()}
        if ai:
            acceptance['2'] = None
        orders = {str(p): {'accepted': bot.accepted, 'refused': bot.refused,
                           'executed': sum(bot.effective.values()), 'execution_refused': sum(bot.execution_refused.values()),
                           **({'walls': bot.walls, 'towers': bot.towers} if hasattr(bot, 'walls') else {}),
                           **({'gatehouses': bot.gatehouses, 'ring_closed': bot.ring_closed}
                              if hasattr(bot, 'ring_closed') else {}),
                           **({'attack_started_tick': bot.attack_started_tick, 'army_max': bot.army_max,
                               'hybrid_error': bot.hybrid_error, 'sorties': bot.sorties,
                               'gate_open_ticks': bot.gate_open_ticks, 'swords_outside_max': bot.swords_outside_max,
                               'attack_orders_accepted': bot.attack_orders_accepted,
                               'attack_orders_executed': bot.attack_orders_executed,
                               'post_outside': bot.post_outside, 'inside_post_demolished': bot.inside_post_demolished,
                               'inside_post_demolition_refused': bot._demolish_failed,
                               'spawn_inside': bot.spawn_inside, 'spawn_outside': bot.spawn_outside}
                              if hasattr(bot, 'attack_started_tick') else {}),
                           **({'engines': bot.engines, 'engines_fired': bot.engines_fired}
                              if hasattr(bot, 'engines') else {})}
                  for p, bot in bots.items()}
        castle2_seats = [str(p) for p in (1, 2) if row[f'p{p}'] in ('castle2', 'castle_assault', 'castle_assault2')]
        ring_closed = all(orders[p]['ring_closed'] for p in castle2_seats) if castle2_seats else None
        # Siege seats' engines built, summed (None when no siege seat), like ring_closed.
        siege_seats = [p for p in orders if 'engines' in orders[p]]
        engines = sum(orders[p]['engines'] for p in siege_seats) if siege_seats else None
        model_settings = {str(p): bot.model_settings() for p, bot in bots.items()
                          if row[f'p{p}'].startswith('llm:')}
        return dict(row, **({'model_settings': model_settings} if model_settings else {}),
                    winner=outcome.get('winner'), reason=outcome.get('reason'),
                    ticks=sum(e['ticks_run'] for e in slices), slices=len(slices), acceptance=acceptance,
                    orders=orders, ring_closed=ring_closed, engines=engines), entries
    finally:
        if handle is not None:
            launcher.stop(handle)

def replay_ai(original, players, key):
    mvm_replay.verify(original, key.encode())
    completed = mvm_replay.slices(original)
    starts = [e for e in original if e.get('kind') == 'mvm_start']
    if len(starts) != 1 or starts[0].get('input_history_complete') is not True or starts[0].get('ai_seat') != 2:
        raise ValueError('replay unavailable: missing complete AI-seat input history')
    if any(e.get('kind') == 'timeout' for e in original):
        raise ValueError('replay of timed-out turns is not supported')
    for slice_entry in completed:
        n = slice_entry['slice']
        ended = False
        for e in (e for e in original if e.get('kind') == 'input' and e.get('slice') == n):
            player, cmd, args = e.get('player'), e.get('cmd'), e.get('args')
            if player != 1 or not isinstance(cmd, str) or not isinstance(args, dict) or ended:
                raise ValueError(f'slice {n} has malformed input')
            if cmd == 'end_turn':
                if set(args) != {'max_ticks'}:
                    raise ValueError(f'slice {n} lacks end-turn length')
                players[1].end_turn(args['max_ticks'])
                ended = True
            else:
                players[1]._call(cmd, **args)
        if not ended:
            raise ValueError(f'slice {n} lacks end-turn input')

def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

def run_dir(args):
    if not args.run or args.run in ('.', '..') or Path(args.run).name != args.run:
        raise ValueError('run must be a single directory name')
    return Path(args.dir) / args.run

def get_key(directory, create=False):
    path = directory / 'log.key'
    if create and not path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'w') as f:
                f.write(secrets.token_hex(32))
    return path.read_text().strip()

def git_sha():
    # The droplet copy is rsynced without .git: pass BENCH_GIT_SHA from the checkout.
    if os.environ.get('BENCH_GIT_SHA'):
        return os.environ['BENCH_GIT_SHA']
    found = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True)
    return found.stdout.strip() if found.returncode == 0 else 'unknown'

def cmd_play(args):
    directory = run_dir(args)
    key = get_key(directory, create=True)
    logs = directory / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    results = directory / 'results.jsonl'
    existing = read_jsonl(results) if results.exists() else []
    seen = {row['match_id'] for row in existing if 'error' not in row}  # error rows are retried
    rows = [r for r in load_schedule(args.schedule) if r['match_id'] not in seen]
    launcher = DockerLauncher('mvm-league-' + args.run)
    film_launcher = DockerLauncher('mvm-replay-' + args.run) if args.film else None
    env = dict(os.environ)
    replay_env = {name: env.get(name) for name in ('BENCH_DRAW_EVERY', 'BENCH_NO_CHARGE')}
    sha = git_sha()
    def work(row):
        try:
            result, entries = play_match(row, launcher, key, env)
            dest = logs / (row['match_id'] + '.jsonl')
            tmp = dest.with_suffix('.tmp')
            tmp.write_text(''.join(json.dumps(e, sort_keys=True) + '\n' for e in entries))
            tmp.replace(dest)
        except Exception as exc:
            result = dict(row, error=f'{type(exc).__name__}: {exc}')
        result.update(git_sha=sha, image=env.get('BENCH_IMAGE', 'crusader-base:1.41'),
                      replay_env=replay_env)
        if args.film and 'error' not in result:  # film every match: a free replay, which also proves REPLAY-SAME
            try:
                result['film'] = str(replay_match(result, directory, key, film_launcher, args.film, args.film_seat))
            except Exception as exc:  # a failed film or replay is recorded, the match result stands
                result['film_error'] = f'{type(exc).__name__}: {exc}'
        return result
    with ThreadPoolExecutor(max_workers=args.jobs) as pool, results.open('a') as output:
        futures = [pool.submit(work, row) for row in rows]
        for future in as_completed(futures):
            output.write(json.dumps(future.result(), sort_keys=True) + '\n')
            output.flush()
    print(f'PLAY DONE {len(rows)} new {len(existing)+len(rows)} total')

def cmd_verify(args):
    directory = run_dir(args)
    key = get_key(directory).encode()
    rows = read_jsonl(directory / 'results.jsonl')
    paths = sorted((directory / 'logs').glob('*.jsonl'))
    expected = {r['match_id'] for r in rows if 'error' not in r}
    if {p.stem for p in paths} != expected:
        raise ValueError('saved logs do not match successful results')
    for path in paths:
        mvm_replay.verify(read_jsonl(path), key)
    print(f'LOGS VERIFIED {len(paths)}')

def replay_environment(row, current, image=None):
    env = dict(current)
    env['BENCH_IMAGE'] = row['image'] if image is None else image
    for name in ('BENCH_DRAW_EVERY', 'BENCH_NO_CHARGE'):
        value = row['replay_env'][name]
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env


PID_LOCK = __import__('threading').Lock()  # BENCH_CONTAINER_ID is process-wide: pick each game's pid one at a time


def start_film(container, out, players, seat=1):
    """Record the replay's game screen with tools/film.py (droplet host, root): ffmpeg through nsenter, and the
    director's camera following fights and orders. Camera writes come from outside the game."""
    sys.path.insert(0, str(ROOT / 'tools'))
    import film as film_mod
    out.parent.mkdir(parents=True, exist_ok=True)
    film = film_mod.Film(str(out), seat=seat)
    with PID_LOCK:
        os.environ['BENCH_CONTAINER_ID'] = container
        film.start()  # reads the game pid once and keeps it
    for game in players.values():
        def noted(cmd, _call=game._call, **kw):
            film.note(cmd, kw)
            return _call(cmd, **kw)
        game._call = noted
    return film


def speed_up(src, factor=4):
    """A sped-up copy of a match film (<name>.x4.mp4), for watching a whole 18-month match in a few minutes."""
    dest = src.with_name(src.stem + f'.x{factor}.mp4')
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', str(src), '-filter:v', f'setpts=PTS/{factor}', '-an',
                    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '30', '-movflags', '+faststart', str(dest)], check=True)
    return dest


def format_score_line(match_id, scores, tick=None):
    payload = {str(p): scores[p] for p in (1, 2)}
    if tick is not None:
        payload['tick'] = tick
    return f"SCORE {match_id} {json.dumps(payload, sort_keys=True)}"


def replay_match(row, directory, key, launcher, film_dir=None, film_seat=1, telemetry_dir=None, refusal_wording=False, image=None, score=False):
    """Replay one match from its signed log; compare it with the log (REPLAY-SAME), optionally filming it from one
    seat's side and recording telemetry. Raises if the replay differs."""
    original = read_jsonl(directory / 'logs' / (row['match_id'] + '.jsonl'))
    mvm_replay.verify(original, key.encode())
    env = replay_environment(row, os.environ, image)
    if film_dir:  # every frame drawn; in skirmish this leaves results unchanged (compare below still checks it)
        env['BENCH_DRAW_EVERY'] = '1'
    url, tokens, handle = launcher.start(row['scenario'], row['seed'], key, env)
    film = recorder = None
    out = Path(film_dir) / (row['match_id'] + ('.mp4' if film_seat == 1 else f'.seat{film_seat}.mp4')) if film_dir else None
    try:
        ai = row['p2'].startswith('lord:')
        players = _players(url, tokens, ai)
        if film_dir:
            film = start_film(handle, out, players, film_seat)
        if telemetry_dir:
            import mvm_telemetry
            with PID_LOCK:
                recorder = mvm_telemetry.Recorder(handle, Path(telemetry_dir) / (row['match_id'] + '.telemetry.json.gz'),
                                                  {k: row.get(k) for k in ('match_id', 'unit_id', 'seed', 'scenario', 'p1', 'p2',
                                                                           'winner', 'reason', 'ticks', 'slices')})
            def ended(n, _end=players[1].end_turn):  # both seats' end_turn return once the slice has run
                result = _end(n)
                recorder.slice_end()
                return result
            players[1].end_turn = ended
        if ai:
            replay_ai(original, players, key)
        else:
            mvm_replay.replay(original, players, key.encode())
        differences = mvm_replay.compare(original, launcher.log(handle), key.encode(), refusal_wording=refusal_wording)
        outcome = mvm_replay.slices(original)[-1]['match_over']
        if outcome.get('winner') != row['winner']:
            raise ValueError('result winner differs from signed log')
        if refusal_wording and differences:
            print(f"REPLAY-SAME-EXCEPT-WORDING {row['match_id']} winner={row['winner']} refusals={len(differences)}", flush=True)
            for slice_no, player, cmd, orig, repl in differences:
                print(f"WORDING slice={slice_no} player={player} cmd={cmd} orig={orig[:200]} repl={repl[:200]}", flush=True)
        else:
            print(f"REPLAY-SAME {row['match_id']} winner={row['winner']}", flush=True)
        if score:
            with PID_LOCK:
                os.environ['BENCH_CONTAINER_ID'] = handle
                sys.path.insert(0, str(ROOT / 'bridge'))
                import real_game
                pid = real_game.game_pid()
                scores = {p: real_game.skirmish_score(pid, player=p) for p in (1, 2)}
                try:
                    tick = real_game.i32(pid, real_game.TICK)
                except (OSError, ValueError):
                    tick = None
            print(format_score_line(row['match_id'], scores, tick), flush=True)
    finally:
        if recorder:
            print(f"TELEMETRY {recorder.finish()}", flush=True)
        if film:
            film.finish()
            film.save_clock(1)
        launcher.stop(handle)
    if out:
        print(f"FILM {out} {speed_up(out)}", flush=True)
    return out


def cmd_replay(args):
    directory = run_dir(args)
    key = get_key(directory)
    rows = [r for r in read_jsonl(directory / 'results.jsonl') if r['unit_id'] == args.pair]
    if not rows:
        raise ValueError('unit not found')
    if any('error' in row for row in rows):
        raise ValueError('unit contains a failed match and cannot be fully replayed')
    launcher = DockerLauncher('mvm-replay-' + args.run)
    if args.match:
        rows = [r for r in rows if r['match_id'] == args.match]
    for row in rows:
        replay_match(row, directory, key, launcher, args.film, getattr(args, 'film_seat', 1), args.telemetry,
                     getattr(args, 'allow_refusal_wording', False), getattr(args, 'image', None), getattr(args, 'score', False))

def cmd_league(args):
    if not args.dry_run:
        raise ValueError('league currently requires --dry-run')
    weights = tuple(float(x) for x in args.weights.split(','))
    sampler = LeagueSampler('current', [('snapshot-a', .2), ('snapshot-b', .5), ('snapshot-c', .8)],
                            ['lord:rat', 'lord:wolf'], ['exploiter'], weights, args.seed)
    for _ in range(args.n):
        print(json.dumps(sampler.sample(), sort_keys=True))

def cmd_rate(args):
    import mvm_rating
    report = mvm_rating.rate(read_jsonl(Path(args.results)), anchor=args.anchor, resamples=args.resamples, seed=args.seed)
    players = report['players']
    print('player rating low high games W-D-L')
    for name, row in sorted(players.items(), key=lambda item: -item[1]['rating']):
        print(f"{name} {row['rating']:.1f} {row['low']:.1f} {row['high']:.1f} {row['games']} {row['wins']}-{row['draws']}-{row['losses']}")
    print(f"error rows: {report['errors']}")
    for a, b in itertools.combinations(sorted(players), 2):
        if players[a]['low'] > players[b]['high'] or players[b]['low'] > players[a]['high']:
            print(f'separated: {a} / {b}')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    play = sub.add_parser('play')
    play.add_argument('--schedule', required=True)
    play.add_argument('--run', required=True)
    play.add_argument('--jobs', type=int, default=1)
    play.add_argument('--film', help='film every finished match by replaying it (also checks REPLAY-SAME); droplet host, as root')
    play.add_argument('--film-seat', type=int, choices=(1, 2), default=1, help='seat the camera follows')
    for name, func in [('verify', cmd_verify), ('replay', cmd_replay)]:
        p = sub.add_parser(name)
        p.add_argument('--run', required=True)
        p.add_argument('--dir', default='logs/mvm-league')
        if name == 'replay':
            p.add_argument('--pair', required=True)
            p.add_argument('--match', help='only this match of the pair')
            p.add_argument('--image', help='replay using this image instead of the recorded image')
            p.add_argument('--allow-refusal-wording', action='store_true', help='allow refusal error text to differ')
            p.add_argument('--film', help='directory for one MP4 per replayed match (droplet host, as root)')
            p.add_argument('--film-seat', type=int, choices=(1, 2), default=1, help='seat the camera follows')
            p.add_argument('--telemetry', help='directory: record full-state telemetry of the replay (tools/mvm_telemetry.py)')
            p.add_argument('--score', action='store_true', help='read skirmish scores after replay')
        p.set_defaults(func=func)
    play.add_argument('--dir', default='logs/mvm-league')
    play.set_defaults(func=cmd_play)
    rate = sub.add_parser('rate')
    rate.add_argument('--results', required=True)
    rate.add_argument('--anchor', default='lord:rat')
    rate.add_argument('--resamples', type=int, default=2000)
    rate.add_argument('--seed', type=int, default=1)
    rate.set_defaults(func=cmd_rate)
    league = sub.add_parser('league')
    league.add_argument('--dry-run', action='store_true')
    league.add_argument('--n', type=int, required=True)
    league.add_argument('--weights', default=','.join(map(str, DEFAULT_WEIGHTS)))
    league.add_argument('--seed', type=int, default=1)
    league.set_defaults(func=cmd_league)
    args = parser.parse_args()
    if getattr(args, 'jobs', 1) < 1 or getattr(args, 'n', 0) < 0:
        parser.error('jobs must be positive and n must be non-negative')
    args.func(args)

if __name__ == '__main__':
    main()
