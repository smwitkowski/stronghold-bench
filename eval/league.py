"""Side-swapped league scheduling and bounded concurrent match execution."""
import argparse
import builtins
from contextlib import ExitStack, contextmanager
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import itertools
import json
import math
import re
from pathlib import Path

from .verify import verify, read_log

from decimal import Decimal, InvalidOperation
import fcntl
import os
import shutil
import stat
import threading
import time
import unicodedata

# Per-match outputs, and files every match in the directory shares.
MATCH_SUFFIXES = (".jsonl", ".p1.messages.jsonl", ".p2.messages.jsonl", ".error.jsonl", ".inflight", ".started")
SHARED_FILES = ("results.jsonl", "spend.jsonl", "usage.jsonl", ".league.lock")
# The live replay capture is a by-product, not evidence of an attempt: an earlier replay never blocks resume, and a retry
# replaces it. Its name joins the collision checks, and it never replaces a file that is not a replay.
REPLAY_SUFFIX = ".replay.jsonl"
# ponytail: polls docker cp; a 32 MB capture copied ~12 times at worst. Use a docker exec check if waits get long.
REPLAY_WAIT = 3.0  # seconds after the signed episode is saved for the writer to reach the episode's last slice


def _append_line(stream, line):
    """Append one JSON record under the caller's existing writer lock."""
    size = stream.seek(0, os.SEEK_END)
    if size and os.pread(stream.fileno(), 1, size - 1) != b"\n":
        # A final newline is optional in JSONL. Validate an unterminated
        # record before adding the separator, never paper over a torn write.
        stream.seek(0)
        for prior in stream:
            if prior.strip():
                json.loads(prior)
        line = "\n" + line
    stream.write(line + "\n")
    stream.flush()
    os.fsync(stream.fileno())


def _charged(stream):
    """Net charge across a ledger's records, as the meter totals it."""
    return sum((Decimal(json.loads(line)["charge"]) for line in stream if line.strip()), Decimal(0))


class BudgetMeter:
    """Persist worst-case charges before dispatch, including failed requests."""
    def __init__(self, path, budget, prices):
        self.path = Path(path)
        self.budget = Decimal(str(budget))
        if not self.budget.is_finite() or self.budget < 0:
            raise ValueError("invalid budget")
        self.prices = {}
        for model, rates in prices.items():
            try:
                pair = tuple(Decimal(str(x)) for x in rates)
            except (InvalidOperation, TypeError):
                raise ValueError("invalid model pricing") from None
            if len(pair) not in (2, 3) or any(not x.is_finite() or x < 0 for x in pair):
                raise ValueError("invalid model pricing")
            self.prices[model] = pair
        self.cost = Decimal(0)
        self.actual_cost = Decimal(0)
        self._lock = threading.Lock()

    def reserve(self, model, input_tokens, output_tokens, **context):
        if model not in self.prices:
            raise ValueError(f"missing explicit pricing for {model}")
        input_rate, output_rate = self.prices[model][:2]
        charge = (input_rate * input_tokens + output_rate * output_tokens) / Decimal(1000000)
        # flock protects independent league processes; the thread lock protects
        # the shared meter's match-local accounting.
        with self._lock, self.path.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.seek(0)
            spent = _charged(stream)
            if spent + charge > self.budget:
                raise ValueError("league budget exceeded before LLM dispatch")
            _append_line(stream, json.dumps({"model": model, "charge": str(charge), "input_tokens": input_tokens,
                                             "output_tokens": output_tokens, **context}))
            self.cost += charge
        return charge

    def record_actual(self, model, prompt_tokens, completion_tokens, cost=None, *,
                      generation_id=None, is_byok=None, upstream_inference_cost=None,
                      cached_tokens=None, reserved_charge=None, **context):
        if model not in self.prices:
            raise ValueError(f"missing explicit pricing for {model}")
        input_rate, output_rate = self.prices[model][:2]
        cached = min(cached_tokens or 0, prompt_tokens)
        cached_rate = self.prices[model][2] if len(self.prices[model]) == 3 else input_rate
        estimate = (input_rate * (prompt_tokens - cached) + cached_rate * cached + output_rate * completion_tokens) / Decimal(1000000)
        reported = Decimal(str(cost)) if cost is not None else None
        if reported is not None and (not reported.is_finite() or reported < 0):
            raise ValueError("invalid reported cost")
        charge = estimate if reported is None or is_byok or (reported == 0 and (prompt_tokens or completion_tokens)) else reported
        if context.get("cost_basis") == "uncertain":
            charge = reserved_charge
        elif context.get("cost_basis") == "rejected":
            charge = Decimal(0)
        if reserved_charge is not None:
            adjustment = charge - reserved_charge
            if adjustment:
                with self._lock, self.path.open("a+", encoding="utf-8") as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX)
                    _append_line(stream, json.dumps({"model": model, "charge": str(adjustment),
                                                     "kind": "actual_adjustment", **context}))
                    self.cost += adjustment
        usage_path = self.path.parent / "usage.jsonl"
        entry = {
            "kind": "actual",
            **context,
            "model": model,
            "charge": str(charge),
            "prompt_tokens": int(prompt_tokens),
            "completion_tokens": int(completion_tokens),
        }
        if cost is not None:
            entry["provider_cost"] = str(reported)
        if generation_id is not None:
            entry["generation_id"] = generation_id
        if is_byok is not None:
            entry["is_byok"] = is_byok
        if upstream_inference_cost is not None:
            entry["upstream_inference_cost"] = str(upstream_inference_cost)
        if cached_tokens is not None:
            entry["cached_tokens"] = int(cached_tokens)
        with self._lock, usage_path.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            _append_line(stream, json.dumps(entry))
            self.actual_cost += charge
        return charge



MODEL_PREFIXES = ("llm:", "repl:")


def paid_policy(policy):
    return policy.startswith(MODEL_PREFIXES) and policy != "repl:mock-scripted"


def scaffold_fields(policy, bot):
    if policy.startswith("llm:"):
        return {"scaffold": "react"}
    if policy.startswith("repl:"):
        if bot is None:
            return {"scaffold": "repl"}
        return {"scaffold": "repl", "prompt_hash": bot.prompt_hash,
                "sandbox": bot.sandbox, "sub_llm_calls": bot.sub_llm_calls}
    return {}


def schedule(players, seeds, scenario="pvp-ltn-fast"):
    rows = []
    for a, b in itertools.combinations(players, 2):
        for seed in seeds:
            from urllib.parse import quote
            unit = f"{quote(a, safe='')}-vs-{quote(b, safe='')}-s{seed}"
            for seat, (p1, p2) in enumerate(((a, b), (b, a)), 1):
                rows.append(dict(match_id=f"{unit}-{seat}", unit_id=unit, p1=p1, p2=p2, seed=seed, scenario=scenario))
    return rows


def _error_result(row, exc):
    # Provider exception messages can include response bodies and request details,
    # and a dynamic class name can carry private text too.
    error = type(exc).__name__ if getattr(builtins, type(exc).__name__, None) is type(exc) else "ProviderError"
    try:
        status = getattr(exc, "status_code", None)
    except Exception:
        status = None
    if type(status) is int and 100 <= status <= 599:
        error += f" HTTP {status}"
    elif (type(exc) is ValueError and len(exc.args) == 1 and type(exc.args[0]) is str
          and exc.args[0] == "match exceeded reserved budget"):
        error += ": match exceeded reserved budget"
    result = {**row, "status": "error", "error": error, "winner": None, "outcome": None}
    seats = {p: scaffold_fields(row.get("p" + p, ""), None) for p in ("1", "2")}
    if any(seats.values()):
        result["seats"] = {p: seat for p, seat in seats.items() if seat}
    try:
        usage = getattr(exc, "match_usage", None)
        if isinstance(usage, dict):
            for field in ("cost", "actual_cost", "requests", "cached_tokens"):
                value = usage.get(field)
                if type(value) is int or (type(value) is float and math.isfinite(value)):
                    result[field] = value
            # Never copy arbitrary exception fields or provider text into results.
            for p, seat in result.get("seats", {}).items():
                stats = usage.get("seats", {}).get(p, {})
                for key in ("requests", "prompt_tokens", "completion_tokens", "cached_tokens", "sub_llm_calls"):
                    if type(stats.get(key)) is int and stats[key] >= 0:
                        seat[key] = stats[key]
                if type(stats.get("actual_cost")) in (int, float) and math.isfinite(stats["actual_cost"]):
                    seat["actual_cost"] = stats["actual_cost"]
                digest = stats.get("prompt_hash")
                if isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest):
                    seat["prompt_hash"] = digest
                if stats.get("sandbox") in ("docker", "subprocess"):
                    seat["sandbox"] = stats["sandbox"]
    except Exception:
        pass
    return result


def _check_output_paths(rows):
    # Case-insensitive and normalization-insensitive, as on default macOS volumes.
    owners = {name: None for name in SHARED_FILES}
    for row in rows:
        match_id = row["match_id"]
        # A str subclass (such as a str Enum) can format differently from how it concatenates.
        if type(match_id) is not str:
            raise ValueError(f"match_id must be a plain str, got {type(match_id).__name__}")
        # <id>.replay.jsonl is the replay of <id>: an ID ending in .replay would share it with another match's.
        if unicodedata.normalize("NFC", match_id).casefold().endswith(".replay"):
            raise ValueError(f"match_id must not end in .replay: {match_id}")
        for suffix in MATCH_SUFFIXES + (REPLAY_SUFFIX,):
            name = unicodedata.normalize("NFC", match_id + suffix).casefold()
            if owners.setdefault(name, match_id) != match_id:
                raise ValueError(f"match output path collides with another file: {match_id}")


def _check_plain(path):
    """Refuse a file that exists but is linked or not a regular file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise RuntimeError(f"linked or non-regular file requires review: {Path(path).name}")


def _terminal_looking(path):
    try:
        return any(e.get("kind") == "match_end" or (e.get("kind") == "slice" and e.get("match_over") is not None)
                   for e in read_log(path))
    except (OSError, ValueError, AttributeError):
        return True


def _pending_matches(rows, results, metered=False):
    _check_output_paths(rows)
    for name in SHARED_FILES[:3]:
        _check_plain(results.parent / name)
    previous = read_log(results) if results.exists() else []
    completed = {r["match_id"] for r in previous if r.get("status") != "budget_stopped"}
    stopped = {r["match_id"] for r in previous if r.get("status") == "budget_stopped"}
    # A retry may spend only against a complete record of earlier spending.
    spend = results.parent / "spend.jsonl"
    if metered and stopped and not spend.exists():
        raise RuntimeError("budget-stopped results have no spend.jsonl; reconcile manually before retrying")
    if metered:
        # A partial restore can keep paid results while losing their reservations.
        # usage.jsonl from runs through 2f04a6a can re-record a refunded
        # reservation, so it is no lower bound.
        prior = sum((Decimal(str(r["cost"])) for r in previous if type(r.get("cost")) in (int, float)
                     and math.isfinite(r["cost"]) and r["cost"] > 0), Decimal(0))
        if prior > 0:
            if not spend.exists():
                raise RuntimeError("prior paid results have no spend.jsonl; reconcile manually before retrying")
            with spend.open(encoding="utf-8") as stream:
                # Result costs are floats, each within 2**-53 of its exact charge.
                if _charged(stream) + max(Decimal("1e-9"), prior * Decimal(2) ** -52) < prior:
                    raise RuntimeError("spend.jsonl totals less than prior recorded costs; reconcile manually")
    for name in ("spend.jsonl", "usage.jsonl"):
        if (results.parent / name).exists():
            unaccounted = {r.get("match_id") for r in read_log(results.parent / name)} - completed - stopped - {None}
            if unaccounted:
                raise RuntimeError(f"{name} names a match with no result row; reconcile manually: {min(map(str, unaccounted))}")
    pending = []
    seen = set()
    # Directories written before .replay IDs were refused can hold a recorded <id>.replay whose episode is <id>'s replay name.
    recorded = {unicodedata.normalize("NFC", str(r.get("match_id"))).casefold() for r in previous}
    for row in rows:
        match_id = row["match_id"]
        if match_id in completed:
            continue
        if not match_id or Path(match_id).name != match_id or match_id in seen:
            raise ValueError("invalid or duplicate pending match ID")
        # Another match's output blocks the batch; an empty or torn file does not (export leaves it untouched).
        if unicodedata.normalize("NFC", match_id + ".replay").casefold() in recorded \
                or _signed_looking(results.parent / (match_id + REPLAY_SUFFIX)):
            raise RuntimeError(f"replay path holds another match's output; reconcile manually: {match_id}")
        seen.add(match_id)
        # Check the entire batch before dispatch. An episode alone cannot prove
        # a verified outcome, and an external owner's start marker is binding.
        suffixes = MATCH_SUFFIXES[3:] if match_id in stopped else MATCH_SUFFIXES
        if any(os.path.lexists(results.parent / (match_id + suffix)) for suffix in suffixes):
            raise RuntimeError(f"unresolved match attempt requires review: {match_id}")
        # A budget retry reopens its own files; never write through a link.
        for suffix in MATCH_SUFFIXES[:3]:
            _check_plain(results.parent / (match_id + suffix))
        # A budget stop never ends the game; a finished episode came from a later, unrecorded attempt.
        if match_id in stopped and os.path.lexists(results.parent / (match_id + ".jsonl")) \
                and _terminal_looking(results.parent / (match_id + ".jsonl")):
            raise RuntimeError(f"budget-stopped match has a terminal episode; reconcile manually: {match_id}")
        pending.append(row)
    return pending


def cli_budget(players, budget):
    if budget is None and any(p.startswith("repl:") and paid_policy(p) for p in players):
        raise ValueError("paid REPL seats require an explicit --budget")
    return 0 if budget is None else budget


def run_league(rows, directory, runner, *, jobs=1, budget=None, prices=None, max_seconds=None, continue_on_error=False, max_output_tokens=12288, max_input_tokens=114688, timeout=180.0):
    """Run matches via runner(row, log_path) -> (result, HMAC key).

    Runner owns its container and must close it before returning or raising.
    A result may include cost; reserve the declared cost before dispatch.
    On a match exception, record the failure and drain already submitted matches
    before raising. With continue_on_error, also dispatch the remaining matches.
    """
    implicit_budget = budget is None
    if implicit_budget:
        budget = 25
    if jobs < 1 or budget < 0:
        raise ValueError("invalid jobs or budget")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # One owner per directory from preflight through result collection.
    try:
        fd = os.open(directory / ".league.lock", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    except OSError as exc:
        raise RuntimeError(f"linked or non-regular file requires review: .league.lock ({exc.strerror})") from None
    lock = os.fdopen(fd, "a")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise RuntimeError("linked or non-regular file requires review: .league.lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise RuntimeError(f"another league runner owns {directory}") from None
    except BaseException:
        lock.close()
        raise
    with lock:
        # Validate and dispatch one snapshot: an iterable may be single-use, change
        # between traversals or reuse one mutable mapping.
        rows = [dict(row) for row in rows]
        results = directory / "results.jsonl"
        pending = _pending_matches(rows, results, runner is run_match)
        if runner is run_match:
            for row in pending:
                for player in (row.get("p1", ""), row.get("p2", "")):
                    model = player.partition(":")[2]
                    if paid_policy(player) and model not in (prices or {}):
                        raise ValueError(f"missing explicit pricing for {model}")
                    if implicit_budget and player.startswith("repl:") and paid_policy(player):
                        raise ValueError("paid REPL seats require an explicit budget")
        # Require a declared upper bound for any paid work; zero is for scripted bots.
        reserved = 0.0
        selected = []
        for row in pending:
            cost = float(row.get("budget", 0))
            if cost < 0 or reserved + cost > budget:
                raise ValueError("league budget exceeded")
            reserved += cost
            selected.append(row)
        # Error rows copy the schedule row; an unserializable one would lose its result.
        json.dumps(selected, sort_keys=True)
        def execute(row):
            path = directory / (row["match_id"] + ".jsonl")
            if runner is run_match:
                meter = BudgetMeter(directory / "spend.jsonl", budget, prices or {})
                result, key = runner(row, path, meter=meter, max_seconds=max_seconds,
                                     max_output_tokens=max_output_tokens,
                                     max_input_tokens=max_input_tokens, timeout=timeout)
            else:
                if any(str(row.get(f"p{p}", "")).startswith(MODEL_PREFIXES) for p in (1, 2)):
                    raise ValueError("LLM matches require the metered built-in runner")
                result, key = runner(row, path)
            try:
                audit = verify(path, key)
                if result.get("status") == "forfeit":
                    if not audit["valid"] or audit["outcome"] is not None or result.get("forfeit_player") not in (1, 2) or result.get("winner") != 3 - result["forfeit_player"]:
                        raise ValueError(f"invalid forfeit log: {row['match_id']}")
                    return {**row, **result, "outcome": {"winner": result["winner"], "reason": "forfeit", "player": result["forfeit_player"]},
                            "outcome_signed": False}
                if result.get("status") == "unfinished":
                    if not audit["valid"] or audit["outcome"] is not None:
                        raise ValueError(f"invalid, failed or incomplete match log: {row['match_id']}")
                    if runner is not run_match and float(result.get("cost", 0)) > float(row.get("budget", 0)):
                        raise ValueError("match exceeded reserved budget")
                    status = "budget_stopped" if result.get("unfinished_reason") == "budget" else "unfinished"
                    return {**row, **result, "status": status, "outcome": None}
                if (not audit["valid"] or not isinstance(audit["outcome"], dict)
                        or "winner" not in audit["outcome"] or audit["outcome"].get("error")):
                    raise ValueError(f"invalid, failed or incomplete match log: {row['match_id']}")
                winner = audit["outcome"]["winner"]
                if winner not in (None, 1, 2) or result.get("winner") != winner:
                    raise ValueError(f"result disagrees with signed outcome: {row['match_id']}")
                if runner is not run_match and float(result.get("cost", 0)) > float(row.get("budget", 0)):
                    raise ValueError("match exceeded reserved budget")
                return {**row, **result, "outcome": audit["outcome"]}
            except Exception as exc:
                exc.match_usage = {k: result[k] for k in ("cost", "actual_cost", "requests", "cached_tokens", "seats") if k in result}
                raise
        from env.container import container_signal_scope
        with container_signal_scope():
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                # Do not queue the entire schedule: shutting down an executor still
                # runs queued jobs, even if the collector has stopped reading them.
                remaining = iter(selected)
                active = {}
                failure = None
                # Admission and a worker's failure flag share one lock, so no match
                # starts after any worker has failed unless continue_on_error is set.
                gate = threading.Lock()
                worker_failed = threading.Event()

                def attempt(row):
                    try:
                        return execute(row)
                    except BaseException:
                        if not continue_on_error:
                            with gate:
                                worker_failed.set()
                        raise

                while True:
                    with gate:
                        if failure is None and not worker_failed.is_set():
                            for row in itertools.islice(remaining, jobs - len(active)):
                                marker = directory / (row["match_id"] + ".inflight")
                                try:
                                    marker.touch(exist_ok=False)
                                    # The worker gets a copy; error rows use the pristine row.
                                    fallback = json.dumps({"match_id": row["match_id"], "status": "error",
                                                           "error": "ProviderError", "winner": None, "outcome": None})
                                    active[pool.submit(attempt, dict(row))] = row, marker, fallback
                                except Exception as exc:
                                    # Admission failures are not match outcomes. Drain
                                    # earlier submissions even in continue-on-error mode.
                                    failure = exc
                                    break
                    if not active:
                        break
                    wait(active, return_when=FIRST_COMPLETED)
                    # Record every finished match before refilling any slot.
                    while done := [future for future in active if future.done()]:
                        for future in done:
                            row, marker, fallback = active.pop(future)
                            try:
                                line = json.dumps(future.result(), sort_keys=True)
                            except Exception as exc:
                                if not continue_on_error and failure is None:
                                    failure = exc
                                try:
                                    line = json.dumps(_error_result(row, exc), sort_keys=True)
                                except Exception:
                                    line = fallback
                            with results.open("a+", encoding="utf-8") as stream:
                                _append_line(stream, line)
                            try:
                                marker.unlink()
                            except Exception as exc:
                                # The row is synced, but the stale marker quarantines
                                # this match on resume. Stop admitting; drain the rest.
                                if failure is None:
                                    failure = exc
                if failure is not None:
                    raise failure
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", nargs="+", required=True)
    parser.add_argument("--seeds", nargs="+", type=int, default=[1])
    parser.add_argument("--scenario", default="pvp-ltn-fast")
    parser.add_argument("--output", required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--budget", type=float)
    parser.add_argument("--max-seconds", type=float, default=None)
    parser.add_argument("--max-output-tokens", type=int, default=12288)
    parser.add_argument("--max-input-tokens", type=int, default=114688)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--prices", default="{}", help="JSON mapping model to [input, output] USD per million tokens")
    parser.add_argument("--continue-on-error", action="store_true", help="Keep scheduling matches after recording a match error")
    args = parser.parse_args(argv)
    run_league(schedule(args.players, args.seeds, args.scenario), args.output, run_match,
               jobs=args.jobs, budget=cli_budget(args.players, args.budget), prices=json.loads(args.prices), max_seconds=args.max_seconds,
               continue_on_error=args.continue_on_error, max_output_tokens=args.max_output_tokens,
               max_input_tokens=args.max_input_tokens, timeout=args.timeout)


def _first_row(path):
    """The first JSON row of a regular file (never a link), or None if absent, empty, torn or not an object."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, "rb") as stream:
            first = json.loads(stream.readline(1 << 20))
        return first if isinstance(first, dict) else None
    except Exception:
        return None


def _is_replay(path):
    """A regular file whose first row has exactly the capture header's keys, kind header and format the int 1."""
    from bridge.replay_capture import HEADER_KEYS
    first = _first_row(path)
    return (first is not None and first.keys() == HEADER_KEYS and first["kind"] == "header"
            and type(first["format"]) is int and first["format"] == 1)


def _signed_looking(path):
    """A regular file whose first row is a signed start record: some match's episode, never replaced or removed."""
    first = _first_row(path)
    return first is not None and first.get("kind") == "start" and "mac" in first


def _last_slice(path):
    """The episode's last signed slice number, or None; a hint for _export_replay, so it never raises."""
    try:
        return max((r["slice"] for r in read_log(path) if r.get("kind") == "slice" and type(r.get("slice")) is int), default=None)
    except Exception:
        return None


def _covers(path, last_slice):
    """True once a capture has a row for the episode's last signed slice, or has ended. Reads only the tail (two
    frames' worth), so the check stays cheap inside the export deadline."""
    from bridge.replay_capture import MAX_FRAME_BYTES
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2 * MAX_FRAME_BYTES))
            tail = f.read()
        for line in reversed(tail.splitlines()):
            try:
                row = json.loads(line)
            except ValueError:
                continue  # torn last line, or the first partial line of the tail
            if isinstance(row, dict) and (row.get("kind") == "capture_end" or last_slice is None
                                          or type(row.get("slice")) is int and row["slice"] >= last_slice):
                return True
    except Exception:
        pass
    return False


def _export_replay(container, episode_name, log_path, last_slice=None):
    """Best effort, after the signed episode is saved: copy that episode's fresh capture to <match>.replay.jsonl, through
    a temp file and os.replace, leaving FREE_RESERVE_BYTES free. It replaces only nothing, a link (detached, never
    written through) or an earlier capture (exact header schema); anything else is left untouched and the export
    skipped. Nothing is ever deleted: a stale capture stays, and build ignores it because its frames' fingerprints match
    none of this episode's signed slices. The copy waits for the capture to reach last_slice (the episode's last signed
    slice) until a hard REPLAY_WAIT deadline. Never raises."""
    import shutil
    import sys
    import tempfile
    from bridge.replay_capture import MAX_MATCH_BYTES, enabled, has_room
    target, partial = Path(log_path).with_suffix(REPLAY_SUFFIX), None
    replaceable = lambda: not os.path.lexists(target) or os.path.islink(target) or _is_replay(target)
    try:
        if not (episode_name or "").startswith("episode-") or not enabled() or not hasattr(container, "replays"):
            return
        if not replaceable():
            print(f"replay export skipped: {target.name} is not a replay file; left untouched", file=sys.stderr)
            return
        name = "replay-" + episode_name.removeprefix("episode-")
        deadline = time.perf_counter() + REPLAY_WAIT
        with tempfile.TemporaryDirectory() as tmp:
            source = kept = None  # the newest complete copy so far, and its stage; kept until a newer one succeeds
            for attempt in itertools.count():
                if not has_room(tmp, MAX_MATCH_BYTES):
                    break
                stage, found = Path(tmp) / str(attempt), None
                remaining = deadline - time.perf_counter()  # the last step before the copy: none starts late
                if remaining <= 0:
                    break
                try:
                    container.replays(stage, timeout=remaining)
                    found = next((p for p in stage.rglob(name) if _is_replay(p)), None)
                except Exception:  # not there yet (no directory or file), or the copy ran out of time
                    pass
                if found is None:
                    shutil.rmtree(stage, ignore_errors=True)
                else:  # the writer only appends: a newer copy holds everything the older one did
                    if source is not None:
                        shutil.rmtree(kept, ignore_errors=True)
                    source, kept = found, stage
                    if _covers(source, last_slice):
                        break
                if deadline - time.perf_counter() <= 0.25:  # no room for another useful attempt
                    break
                time.sleep(0.25)
            if source is None or not has_room(target.parent, source.stat().st_size):
                return
            fd, partial = tempfile.mkstemp(prefix=".replay-", dir=target.parent)
            os.close(fd)
            shutil.copyfile(source, partial)
            if replaceable():
                os.replace(partial, target)
                partial = None
    except Exception:
        pass
    finally:
        if partial is not None:
            try:
                os.unlink(partial)
            except Exception:
                pass


def _private_key_file(path):
    """An existing key must be a private regular file (0600, not a link) before it is archived or kept."""
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
        raise RuntimeError(f"key {path} must be a private regular file (0600, one link); reconcile manually")


def _archive_marker(key_path):
    return key_path.with_name(f".{key_path.name.removesuffix('.key')}.archiving")


def check_attempt(log_path):
    """Refuse an ambiguous earlier attempt before a fresh key is saved: an interrupted archive (its marker is left), an
    active log without its key, or an active log that shares an inode with another name (a half-finished archive)."""
    log_path = Path(log_path)
    key_path = log_path.parent / "keys" / (log_path.name.removesuffix(".jsonl") + ".key")
    if os.path.lexists(_archive_marker(key_path)):
        raise RuntimeError(f"an earlier attempt's archive was interrupted; reconcile manually: {log_path.name}")
    if os.path.lexists(log_path):
        info = os.lstat(log_path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RuntimeError(f"active log is linked or not a regular file; reconcile manually: {log_path.name}")
        if not os.path.lexists(key_path):
            raise RuntimeError(f"active log has no saved key; reconcile manually: {log_path.name}")
    if os.path.lexists(key_path):
        _private_key_file(key_path)


def _set_aside(log_path, key_path):
    """Move an earlier attempt's log and key together to the first free <match>.attempt-<n> names, so a retry never
    replaces a key whose log still exists. A marker brackets the links and unlinks: if any step is interrupted the marker
    stays, and check_attempt refuses the next attempt until someone reconciles by hand, so no step can lose a pair."""
    stem = key_path.name.removesuffix(".key")
    log_path = Path(log_path)
    for n in range(1, 1000):
        moves = [(key_path, key_path.with_name(f"{stem}.attempt-{n}.key"))]
        if os.path.lexists(log_path):
            moves.append((log_path, log_path.with_name(f"{stem}.attempt-{n}.jsonl")))
        if any(os.path.lexists(target) for _, target in moves):
            continue
        marker = _archive_marker(key_path)
        os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
        for source, target in moves:
            os.link(source, target, follow_symlinks=False)
        for source, _ in moves:
            os.unlink(source)
        os.unlink(marker)
        return
    raise RuntimeError(f"too many earlier attempts of {stem}; reconcile manually")


def save_key(log_path, key):
    """Keep a match's log key beside its league directory, privately: <dir>/keys/<match>.key (directory 0700, file 0600).
    An existing key is never replaced: after check_attempt, a retry first moves the earlier attempt's log and key together
    to <match>.attempt-<n>.jsonl and keys/<match>.attempt-<n>.key. results.jsonl never holds the key; eval.clips
    --key-file and eval.replay --key read it to authenticate."""
    keys = Path(log_path).parent / "keys"
    keys.mkdir(mode=0o700, exist_ok=True)
    if keys.is_symlink() or stat.S_IMODE(keys.stat().st_mode) & 0o077:
        raise RuntimeError(f"key directory {keys} must be a private directory (chmod 700), not a link")
    check_attempt(log_path)
    path = keys / (Path(log_path).name.removesuffix(".jsonl") + ".key")
    if os.path.lexists(path):
        _set_aside(log_path, path)
    temporary = keys / f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(key.encode() if isinstance(key, str) else key)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path, follow_symlinks=False)  # fails if the name is taken: never replaces a key
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _publish(source, destination):
    """Copy a signed log into place through a new temporary file and os.replace: an existing name is swapped, never
    opened or truncated, so an inode another name still holds keeps its bytes."""
    destination = Path(destination)
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        with os.fdopen(fd, "wb") as stream, open(source, "rb") as src:
            shutil.copyfileobj(src, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _match_usage(row, bots, meter):
    seats = {}
    for p, bot in bots.items():
        sub = getattr(bot, "sub", None)
        seat = scaffold_fields(row[f"p{p}"], bot)
        seat["requests"] = getattr(bot, "request_count", 0)
        for key in ("prompt_tokens", "completion_tokens", "cached_tokens", "cost"):
            # Requests count parent rounds only. Include depth-one usage in totals.
            seat["actual_cost" if key == "cost" else key] = (
                getattr(bot, "actual_" + key, 0) + getattr(sub, "sub_llm_" + key, 0))
        seats[str(p)] = seat
    return dict(cost=float(meter.cost) if meter else 0, actual_cost=float(meter.actual_cost) if meter else 0,
                requests=sum(s["requests"] for s in seats.values()),
                cached_tokens=sum(s["cached_tokens"] for s in seats.values()), seats=seats)


@contextmanager
def _capture_usage(row, bots, meter):
    # Outermost scope so even cleanup and episode export failures retain usage.
    try:
        yield
    except Exception as exc:
        exc.match_usage = _match_usage(row, bots, meter)
        raise


def run_match(row, log_path, *, meter=None, max_seconds=None, max_output_tokens=12288, max_input_tokens=114688, timeout=180.0):
    """Play one match in an owned container and export its log."""
    from env.container import BridgeContainer
    from env.opponents import make_opponent, MalformedTurnForfeit
    if any(paid_policy(row[f"p{p}"]) for p in (1, 2)) and meter is None:
        raise ValueError("LLM league matches require a meter")
    for policy in (row["p1"], row["p2"]):
        if policy.startswith("repl:") and paid_policy(policy) and policy[5:] not in meter.prices:
            raise ValueError(f"missing explicit pricing for {policy[5:]}")
    import tempfile
    import shutil
    bots = {}
    with (_capture_usage(row, bots, meter),
          BridgeContainer(scenario=row["scenario"], seed=row["seed"]) as container,
          ExitStack() as sessions):
        save_key(log_path, container.log_key)  # before any play, so an error log can be authenticated too
        clients = {}
        outcome = None
        forfeit_player = None
        failed = True
        try:
            active = (1,) if row.get("p2") == "cpu" else (1, 2)
            for p in active:
                clients[p] = container.client(p)
            scenario_path = Path(__file__).resolve().parent.parent / "bridge" / "scenarios" / f"{row['scenario']}.json"
            scenario = json.loads(scenario_path.read_text()) if any(row[f"p{p}"].startswith(MODEL_PREFIXES) for p in active) else None
            transcript_paths = {p: Path(log_path).with_suffix(f".p{p}.messages.jsonl") for p in active}
            for p in active:
                policy = row[f"p{p}"]
                options = {}
                if policy.startswith(MODEL_PREFIXES):
                    transcript_paths[p].write_text("")
                    options = dict(meter=meter, max_output_tokens=max_output_tokens, max_input_tokens=max_input_tokens,
                                   timeout=timeout, scenario=scenario, transcript_path=transcript_paths[p],
                                   match_id=row["match_id"])
                bots[p] = make_opponent(policy, player=p, **options)
                if policy.startswith("repl:"):
                    sessions.callback(bots[p].close)
            start = time.monotonic()
            unfinished_reason = None
            forfeit_player = None
            while True:
                if max_seconds is not None and time.monotonic() - start >= max_seconds:
                    unfinished_reason = "wall_clock"
                    break
                if len(active) == 1:
                    try:
                        bots[active[0]].step(clients[active[0]])
                    except MalformedTurnForfeit:
                        forfeit_player = active[0]
                        break
                    except ValueError as exc:
                        if str(exc).startswith("league budget exceeded"):
                            unfinished_reason = "budget"
                            break
                        raise
                else:
                    with ThreadPoolExecutor(max_workers=len(active)) as pool:
                        step_futures = {p: pool.submit(bots[p].step, clients[p]) for p in active}
                        for p, future in step_futures.items():
                            try:
                                future.result()
                            except MalformedTurnForfeit:
                                forfeit_player = p
                            except ValueError as exc:
                                if str(exc).startswith("league budget exceeded"):
                                    unfinished_reason = "budget"
                                else:
                                    raise
                if unfinished_reason is not None or forfeit_player is not None:
                    break
                with ThreadPoolExecutor(max_workers=len(active)) as pool:
                    futures = {p: pool.submit(clients[p].end_turn) for p in active}
                    responses = {p: future.result() for p, future in futures.items()}
                for p in active:
                    bots[p].resolved(responses[p])
                outcome = responses[1].get("match_over")
                if outcome:
                    break
            failed = False
            sessions.close()
            usage = _match_usage(row, bots, meter)
            if forfeit_player is not None:
                return {"status": "forfeit", "winner": 3 - forfeit_player,
                        "forfeit_player": forfeit_player, **usage}, container.log_key
            if outcome is None:
                return {"status": "unfinished", "unfinished_reason": unfinished_reason,
                        "winner": None, "outcome": None, **usage}, container.log_key
            return {"status": "finished", "winner": outcome.get("winner"),
                    "outcome": outcome, **usage}, container.log_key
        finally:
            episode_name = last_slice = None
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    container.logs(tmp)
                    candidates = [p for p in Path(tmp).rglob("*.jsonl")
                                  if not p.name.startswith("replay-") and verify(p, container.log_key)["valid"]]
                    if len(candidates) != 1:
                        if not failed:
                            raise ValueError("expected one canonical episode log")
                    else:
                        destination = Path(log_path).with_suffix(".error.jsonl") if failed else log_path
                        _publish(candidates[0], destination)
                        if forfeit_player is not None:
                            _publish(candidates[0], Path(log_path).with_suffix(".error.jsonl"))
                        episode_name = candidates[0].name
                        last_slice = _last_slice(candidates[0])
            finally:
                for client in clients.values():
                    client.close()
            # Only after the signed episode is saved: the replay is a separate, best-effort retrieval.
            _export_replay(container, episode_name, log_path, last_slice)


if __name__ == "__main__":
    main()
