"""Side-swapped league scheduling and bounded concurrent match execution."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import itertools
import json
from pathlib import Path

from .verify import verify, read_log

from decimal import Decimal, InvalidOperation
import fcntl
import os
import threading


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
            if len(pair) != 2 or any(not x.is_finite() or x < 0 for x in pair):
                raise ValueError("invalid model pricing")
            self.prices[model] = pair
        self.cost = Decimal(0)
        self._lock = threading.Lock()

    def reserve(self, model, input_tokens, output_tokens):
        if model not in self.prices:
            raise ValueError(f"missing explicit pricing for {model}")
        input_rate, output_rate = self.prices[model]
        charge = (input_rate * input_tokens + output_rate * output_tokens) / Decimal(1000000)
        # flock protects independent league processes; the thread lock protects
        # the shared meter's match-local accounting.
        with self._lock, self.path.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.seek(0)
            spent = sum((Decimal(json.loads(line)["charge"]) for line in stream if line.strip()), Decimal(0))
            if spent + charge > self.budget:
                raise ValueError("league budget exceeded before LLM dispatch")
            stream.seek(0, 2)
            stream.write(json.dumps({"model": model, "charge": str(charge), "input_tokens": input_tokens,
                                     "output_tokens": output_tokens}) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            self.cost += charge



def schedule(players, seeds, scenario="pvp-ltn-fast"):
    rows = []
    for a, b in itertools.combinations(players, 2):
        for seed in seeds:
            from urllib.parse import quote
            unit = f"{quote(a, safe='')}-vs-{quote(b, safe='')}-s{seed}"
            for seat, (p1, p2) in enumerate(((a, b), (b, a)), 1):
                rows.append(dict(match_id=f"{unit}-{seat}", unit_id=unit, p1=p1, p2=p2, seed=seed, scenario=scenario))
    return rows


def run_league(rows, directory, runner, *, jobs=1, budget=25, prices=None):
    """Run matches via runner(row, log_path) -> (result, HMAC key).

    Runner owns its container and must close it before returning or raising.
    A result may include cost; reserve the declared cost before dispatch.
    """
    if jobs < 1 or budget < 0:
        raise ValueError("invalid jobs or budget")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    results = directory / "results.jsonl"
    completed = {r["match_id"] for r in read_log(results)} if results.exists() else set()
    pending = [r for r in rows if r["match_id"] not in completed]
    # Require a declared upper bound for any paid work; zero is for scripted bots.
    reserved = 0.0
    selected = []
    for row in pending:
        cost = float(row.get("budget", 0))
        if cost < 0 or reserved + cost > budget:
            raise ValueError("league budget exceeded")
        reserved += cost
        selected.append(row)
    def execute(row):
        path = directory / (row["match_id"] + ".jsonl")
        if runner is run_match:
            meter = BudgetMeter(directory / "spend.jsonl", budget, prices or {})
            result, key = runner(row, path, meter=meter)
        else:
            if any(str(row.get(f"p{p}", "")).startswith("llm:") for p in (1, 2)):
                raise ValueError("LLM matches require the metered built-in runner")
            result, key = runner(row, path)
        audit = verify(path, key)
        if (not audit["valid"] or not isinstance(audit["outcome"], dict)
                or "winner" not in audit["outcome"] or audit["outcome"].get("error")):
            raise ValueError(f"invalid, failed or incomplete match log: {row['match_id']}")
        winner = audit["outcome"]["winner"]
        if winner not in (None, 1, 2) or result.get("winner") != winner:
            raise ValueError(f"result disagrees with signed outcome: {row['match_id']}")
        if runner is not run_match and float(result.get("cost", 0)) > float(row.get("budget", 0)):
            raise ValueError("match exceeded reserved budget")
        return {**row, **result, "outcome": audit["outcome"]}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(execute, row) for row in selected]
        for future in as_completed(futures):
            result = future.result()
            with results.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(result, sort_keys=True) + "\n")
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", nargs="+", required=True)
    parser.add_argument("--seeds", nargs="+", type=int, default=[1])
    parser.add_argument("--scenario", default="pvp-ltn-fast")
    parser.add_argument("--output", required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--budget", type=float, default=25)
    parser.add_argument("--prices", default="{}", help="JSON mapping model to [input, output] USD per million tokens")
    args = parser.parse_args(argv)
    run_league(schedule(args.players, args.seeds, args.scenario), args.output, run_match,
               jobs=args.jobs, budget=args.budget, prices=json.loads(args.prices))


def run_match(row, log_path, *, meter=None):
    """Play one match in an owned container and export its log."""
    from env.container import BridgeContainer
    from env.opponents import make_opponent
    if any(row[f"p{p}"].startswith("llm:") for p in (1, 2)) and meter is None:
        raise ValueError("LLM league matches require a meter")
    import tempfile
    import shutil
    with BridgeContainer(scenario=row["scenario"], seed=row["seed"]) as container:
        clients = {p: container.client(p) for p in (1, 2)}
        bots = {p: make_opponent(row[f"p{p}"], player=p, **({"meter": meter} if row[f"p{p}"].startswith("llm:") else {})) for p in (1, 2)}
        try:
            while True:
                for p in (1, 2):
                    bots[p].step(clients[p])
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = {p: pool.submit(clients[p].end_turn) for p in (1, 2)}
                    responses = {p: future.result() for p, future in futures.items()}
                for p in (1, 2):
                    bots[p].resolved(responses[p])
                outcome = responses[1].get("match_over")
                if outcome:
                    break
            with tempfile.TemporaryDirectory() as tmp:
                container.logs(tmp)
                candidates = [p for p in Path(tmp).rglob("*.jsonl") if verify(p, container.log_key)["valid"]]
                if len(candidates) != 1:
                    raise ValueError("expected one canonical episode log")
                shutil.copyfile(candidates[0], log_path)
            return {"winner": outcome.get("winner"), "outcome": outcome, "cost": float(meter.cost) if meter else 0}, container.log_key
        finally:
            for client in clients.values():
                client.close()


if __name__ == "__main__":
    main()
