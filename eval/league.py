"""Side-swapped league scheduling and bounded concurrent match execution.

python -m eval.league --players rush nop --seeds 1 2 --output league-results
appends results.jsonl in completion order. Keep spend.jsonl on resume: it
tracks reservations and adjustments, while usage.jsonl records settled usage.
"""

import argparse
import fcntl
import itertools
import json
import os
import threading
import time
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext, suppress
from decimal import Decimal, InvalidOperation
from functools import cache
from pathlib import Path
from urllib.parse import quote

from ._clients import closing_clients as _closing_clients
from .verify import _iter_log, read_log, verify  # noqa: F401 - keep league.read_log importable


def _append_charge(stream, entry: dict) -> None:
    """Persist a ledger entry while the caller holds the exclusive file lock."""
    stream.seek(0, 2)
    stream.write(json.dumps(entry) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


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
            spent = sum((Decimal(json.loads(line)["charge"]) for line in stream if line.strip()), Decimal(0))
            if spent + charge > self.budget:
                raise ValueError("league budget exceeded before LLM dispatch")
            _append_charge(stream, {
                "model": model, "charge": str(charge), "input_tokens": input_tokens,
                "output_tokens": output_tokens, **context,
            })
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
        if reserved_charge is not None:
            adjustment = charge - reserved_charge
            if adjustment:
                with self._lock, self.path.open("a+", encoding="utf-8") as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX)
                    _append_charge(stream, {
                        "model": model, "charge": str(adjustment),
                        "kind": "actual_adjustment", **context,
                    })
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
            _append_charge(stream, entry)
            self.actual_cost += charge
        return charge


def schedule(players: Iterable[str], seeds: Sequence[int], scenario: str = "pvp-ltn-fast") -> list[dict]:
    """Each pairing and seed shares one unit_id across two distinct match_ids."""
    return list(_iter_schedule(players, seeds, scenario))


def _iter_schedule(players: Iterable[str], seeds: Sequence[int], scenario: str) -> Iterable[dict]:
    """Let the CLI discard completed matches without retaining the entire schedule."""
    @cache
    def encoded(player: str) -> str:
        return quote(player, safe="")

    for a, b in itertools.combinations(players, 2):
        for seed in seeds:
            unit = f"{encoded(a)}-vs-{encoded(b)}-s{seed}"
            for seat, (p1, p2) in enumerate(((a, b), (b, a)), 1):
                yield {
                    "match_id": f"{unit}-{seat}", "unit_id": unit,
                    "p1": p1, "p2": p2, "seed": seed, "scenario": scenario,
                }


def _audited_result(row: dict, result: dict, audit: dict, *, metered: bool) -> dict:
    """Reconcile the runner's report with a signed outcome or valid open log."""
    match_id = row["match_id"]
    outcome = audit["outcome"]
    if result.get("status") == "forfeit":
        # Forfeits are adjudicated outside the referee and have no signed winner.
        player = result.get("forfeit_player")
        if (not audit["valid"] or outcome is not None or player not in (1, 2)
                or result.get("winner") != 3 - player):
            raise ValueError(f"invalid forfeit log: {match_id}")
        outcome = {"winner": result["winner"], "reason": "forfeit", "player": player}
        return {**row, **result, "outcome": outcome, "outcome_signed": False}

    invalid_log = f"invalid, failed or incomplete match log: {match_id}"
    if result.get("status") == "unfinished":
        if not audit["valid"] or outcome is not None:
            raise ValueError(invalid_log)
        if result.get("unfinished_reason") == "budget":
            result = {**result, "status": "budget_stopped"}
    else:
        if (not audit["valid"] or not isinstance(outcome, dict)
                or "winner" not in outcome or outcome.get("error")):
            raise ValueError(invalid_log)
        winner = outcome["winner"]
        if winner not in (None, 1, 2) or result.get("winner") != winner:
            raise ValueError(f"result disagrees with signed outcome: {match_id}")

    if not metered and float(result.get("cost", 0)) > float(row.get("budget", 0)):
        raise ValueError("match exceeded reserved budget")
    return {**row, **result, "outcome": outcome}


_MATCH_USAGE_ATTR = "match_usage"


def _attach_match_usage(exc: Exception, result: dict) -> None:
    """Carry usage across the worker boundary without wrapping the original exception."""
    usage = {k: result[k] for k in ("cost", "actual_cost", "requests") if k in result}
    setattr(exc, _MATCH_USAGE_ATTR, usage)


def run_league(
    rows: Iterable[dict], directory: str | Path, runner, *, jobs: int = 1, budget: float = 25,
    prices=None, max_seconds: float | None = None, continue_on_error: bool = False,
    max_output_tokens: int = 12288, max_input_tokens: int = 114688, timeout: float = 180.0,
) -> Path:
    """Run matches via runner(row, log_path) -> (result, HMAC key).

    Runner owns its container and must close it before returning or raising.
    A result may include cost; reserve the declared cost before dispatch.
    """
    if jobs < 1 or budget < 0:
        raise ValueError("invalid jobs or budget")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    results = directory / "results.jsonl"
    # Any non-budget attempt suppresses retries, including errors and wall-clock stops.
    completed = set()
    if results.exists():
        completed = {r["match_id"] for r in _iter_log(results) if r.get("status") != "budget_stopped"}
    pending = [r for r in rows if r["match_id"] not in completed]
    del completed  # Avoid carrying the resume index into match execution.
    if runner is run_match:
        for row in pending:
            for player in (row.get("p1", ""), row.get("p2", "")):
                if player.startswith("llm:") and player[4:] not in (prices or {}):
                    raise ValueError(f"missing explicit pricing for {player[4:]}")
    # Require a declared upper bound for any paid work; zero is for scripted bots.
    reserved = 0.0
    for row in pending:
        cost = float(row.get("budget", 0))
        if cost < 0 or reserved + cost > budget:
            raise ValueError("league budget exceeded")
        reserved += cost

    def execute(row):
        path = directory / (row["match_id"] + ".jsonl")
        if runner is run_match:
            meter = BudgetMeter(directory / "spend.jsonl", budget, prices or {})
            result, key = runner(row, path, meter=meter, max_seconds=max_seconds,
                                 max_output_tokens=max_output_tokens,
                                 max_input_tokens=max_input_tokens, timeout=timeout)
        else:
            if any(str(row.get(f"p{p}", "")).startswith("llm:") for p in (1, 2)):
                raise ValueError("LLM matches require the metered built-in runner")
            result, key = runner(row, path)
        try:
            audit = verify(path, key)
            return _audited_result(row, result, audit, metered=runner is run_match)
        except Exception as exc:
            _attach_match_usage(exc, result)
            raise

    from env.container import container_signal_scope
    with container_signal_scope():
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            future_to_row = {pool.submit(execute, row): row for row in pending}
            del pending  # Let each row go when its future is consumed.
            for future in as_completed(future_to_row):
                # Release consumed results and exception tracebacks as the league progresses.
                row = future_to_row.pop(future)
                try:
                    result = future.result()
                except Exception as exc:
                    if not continue_on_error:
                        raise
                    result = {**row, "status": "error", "error": f"{type(exc).__name__}: {exc}", "winner": None, "outcome": None,
                              **getattr(exc, _MATCH_USAGE_ATTR, {})}
                with results.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(result, sort_keys=True) + "\n")
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__ and __doc__.splitlines()[0])
    parser.add_argument("--players", nargs="+", required=True)
    parser.add_argument("--seeds", nargs="+", type=int, default=[1])
    parser.add_argument("--scenario", default="pvp-ltn-fast")
    parser.add_argument("--output", required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--budget", type=float, default=0)
    parser.add_argument("--max-seconds", type=float, default=None)
    parser.add_argument("--max-output-tokens", type=int, default=12288)
    parser.add_argument("--max-input-tokens", type=int, default=114688)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--prices", default="{}", help="JSON mapping model to [input, output] USD per million tokens")
    parser.add_argument("--continue-on-error", action="store_true", help="Record per-match exceptions as error rows instead of aborting")
    args = parser.parse_args(argv)
    run_league(_iter_schedule(args.players, args.seeds, args.scenario), args.output, run_match,
               jobs=args.jobs, budget=args.budget, prices=json.loads(args.prices), max_seconds=args.max_seconds,
               continue_on_error=args.continue_on_error, max_output_tokens=args.max_output_tokens,
               max_input_tokens=args.max_input_tokens, timeout=args.timeout)


def run_match(row, log_path, *, meter=None, max_seconds=None, max_output_tokens=12288, max_input_tokens=114688, timeout=180.0):
    """Play one match in an owned container and export its log."""
    from env.container import BridgeContainer
    from env.opponents import make_opponent, MalformedTurnForfeit
    if any(row[f"p{p}"].startswith("llm:") for p in (1, 2)) and meter is None:
        raise ValueError("LLM league matches require a meter")
    import tempfile
    import shutil
    with BridgeContainer(scenario=row["scenario"], seed=row["seed"]) as container, _closing_clients() as clients:
        outcome = None
        forfeit_player = None
        failed = False
        bots = {}
        try:
            active = (1,) if row.get("p2") == "cpu" else (1, 2)
            for p in active:
                clients[p] = container.client(p)
            scenario_path = Path(__file__).resolve().parent.parent / "bridge" / "scenarios" / f"{row['scenario']}.json"
            scenario = json.loads(scenario_path.read_text()) if any(row[f"p{p}"].startswith("llm:") for p in active) else None
            transcript_paths = {p: Path(log_path).with_suffix(f".p{p}.messages.jsonl") for p in active}
            for p in active:
                if row[f"p{p}"].startswith("llm:"):
                    transcript_paths[p].write_text("")
            bots = {p: make_opponent(row[f"p{p}"], player=p, **({"meter": meter, "max_output_tokens": max_output_tokens, "max_input_tokens": max_input_tokens, "timeout": timeout, "scenario": scenario, "transcript_path": transcript_paths[p], "match_id": row["match_id"]} if row[f"p{p}"].startswith("llm:") else {})) for p in active}
            start = time.monotonic()
            unfinished_reason = None
            forfeit_player = None
            with (nullcontext() if len(active) == 1 else ThreadPoolExecutor(max_workers=len(active))) as pool:
                while True:
                    if max_seconds is not None and time.monotonic() - start >= max_seconds:
                        unfinished_reason = "wall_clock"
                        break
                    if pool is None:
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
                        responses = {active[0]: clients[active[0]].end_turn()}
                    else:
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
                        futures = {p: pool.submit(clients[p].end_turn) for p in active}
                        responses = {p: future.result() for p, future in futures.items()}
                    for p in active:
                        bots[p].resolved(responses[p])
                    outcome = responses[1].get("match_over")
                    if outcome:
                        break
            cost = float(meter.cost) if meter else 0
            actual_cost = float(meter.actual_cost) if meter else 0
            requests = sum(getattr(b, "request_count", 0) for b in bots.values())
            cached_tokens = sum(getattr(b, "actual_cached_tokens", 0) for b in bots.values())
            seat_stats = {str(p): {"requests": getattr(b, "request_count", 0),
                                   "prompt_tokens": getattr(b, "actual_prompt_tokens", 0),
                                   "completion_tokens": getattr(b, "actual_completion_tokens", 0),
                                   "cached_tokens": getattr(b, "actual_cached_tokens", 0),
                                   "actual_cost": getattr(b, "actual_cost", 0.0)} for p, b in bots.items()}
            if forfeit_player is not None:
                return {"status": "forfeit", "winner": 3 - forfeit_player,
                        "forfeit_player": forfeit_player, "cost": cost, "actual_cost": actual_cost,
                        "requests": requests, "cached_tokens": cached_tokens, "seats": seat_stats}, container.log_key
            if outcome is None:
                return {
                    "status": "unfinished",
                    "unfinished_reason": unfinished_reason,
                    "winner": None,
                    "outcome": None,
                    "cost": cost,
                    "actual_cost": actual_cost,
                    "requests": requests,
                    "cached_tokens": cached_tokens,
                    "seats": seat_stats,
                }, container.log_key
            return {
                "status": "finished",
                "winner": outcome.get("winner"),
                "outcome": outcome,
                "cost": cost,
                "actual_cost": actual_cost,
                "requests": requests,
                "cached_tokens": cached_tokens,
                "seats": seat_stats,
            }, container.log_key
        except BaseException as exc:
            failed = True
            if isinstance(exc, Exception):
                _attach_match_usage(exc, {
                    "cost": float(meter.cost) if meter else 0,
                    "actual_cost": float(meter.actual_cost) if meter else 0,
                    "requests": sum(getattr(b, "request_count", 0) for b in bots.values()),
                })
            raise
        finally:
            # Diagnostic logs are best effort; a completed match still requires a valid export.
            with suppress(Exception) if failed else nullcontext():
                with tempfile.TemporaryDirectory() as tmp:
                    container.logs(tmp)
                    candidates = [p for p in Path(tmp).rglob("*.jsonl") if verify(p, container.log_key)["valid"]]
                    if len(candidates) != 1:
                        if not failed:
                            raise ValueError("expected one canonical episode log")
                    else:
                        destination = Path(log_path).with_suffix(".error.jsonl") if failed else log_path
                        shutil.copyfile(candidates[0], destination)
                        if forfeit_player is not None:
                            shutil.copyfile(candidates[0], Path(log_path).with_suffix(".error.jsonl"))


if __name__ == "__main__":
    main()
