"""Offline counts from referee logs. No authentication or game access."""
import json
import re
from collections import Counter

from .trace_timing import Parser, run_cli


def _order(value):
    """A queue order is a plain nonnegative int: JSON false must not match order 0."""
    return type(value) is int and value >= 0


def _gold_shortfall(args, error):
    """Return the price per lot and balance only for a consistent purchase refusal."""
    if not isinstance(error, str):
        return None
    match = re.fullmatch(
        r"([0-9]{1,3}) ([a-z_]+) cost ([0-9]{1,12}) gold "
        r"\(([0-9]{1,10}) per 5\); you have (-?[0-9]{1,10}) not yet spent", error)
    if not match:
        return None
    qty, good, cost, price, balance = match.groups()
    qty, cost, price, balance = map(int, (qty, cost, price, balance))
    if (type(args.get("qty")) is int and args["qty"] == qty and args.get("good") == good
            and 0 < qty <= 500 and qty % 5 == 0 and cost == price * (qty // 5) and balance < cost):
        return price, balance
    return None


def summarize(entries, *, legacy_adjacent=False):
    """Use input_seq by default. Bench-v2 stored submissions immediately after inputs."""
    counts = Counter()
    inputs, submissions, executed = {}, {}, {}
    latest = {}
    gold_refusals = {}
    last_slice = 0
    index = -1
    for index, row in enumerate(entries):
        if (not isinstance(row, dict) or type(row.get("seq")) is not int or row["seq"] != index
                or (row.get("kind") == "start") != (index == 0)):
            raise ValueError("expected one contiguous referee log starting at seq 0")
        kind, cmd = row.get("kind"), row.get("cmd")
        if kind not in ("input", "submission", "command") or cmd not in ("build", "trade"):
            continue
        player, turn = row.get("player"), row.get("slice")
        if type(player) is not int or player not in (1, 2) or type(turn) is not int or turn < 0:
            raise ValueError("invalid seat or slice")
        if turn < last_slice:
            # A later slice's record must never be read as history for an earlier one.
            raise ValueError("referee slices regress")
        last_slice = turn
        if kind == "input":
            if not isinstance(row.get("args"), dict):
                raise ValueError("missing input arguments")
            inputs[index] = (player, turn, cmd, row["args"])
            continue
        if legacy_adjacent:
            if "input_seq" in row or "queue_order" in row:
                raise ValueError("legacy mode requires unindexed submission logs")
            if kind == "command":
                if row.get("stage") != "exec":
                    raise ValueError("unsupported legacy command schema")
                # Commands can be reordered across seats and have no input reference.
                counts["legacy_commands_unlinked"] += 1
                continue
            if row.get("stage") not in ("parse", "submit"):
                raise ValueError("unsupported legacy submission schema")
            ref = index - 1
        else:
            ref = row.get("input_seq")
        if (type(ref) is not int or ref not in inputs or inputs[ref][:3] != (player, turn, cmd)
                or type(row.get("ok")) is not bool):
            raise ValueError("unlinked build or trade record")
        if not legacy_adjacent and (kind == "command" or row["ok"]) and not _order(row.get("queue_order")):
            raise ValueError("accepted order without a queue order")
        args = inputs[ref][3]
        market = cmd == "build" and args.get("building") == "market"
        ok = row["ok"]
        if kind == "command":
            if (ref in executed or ref not in submissions or not submissions[ref]["ok"]
                    or row.get("queue_order") != submissions[ref].get("queue_order")):
                raise ValueError("execution without a unique accepted submission")
            executed[ref] = ok
            if market or cmd == "trade":
                counts[("market" if market else "trade") + ("_executed" if ok else "_execution_failed")] += 1
            continue
        if ref in submissions:
            raise ValueError("duplicate submission")
        submissions[ref] = row
        error = row.get("error")
        if market:
            status = "queued" if ok else "other_rejection"
            if not ok and isinstance(error, str):
                match = re.fullmatch(
                    r"market needs ([0-9]{1,10}) wood, [0-9]{1,10} stone, [0-9]{1,10} gold; "
                    r"have (-?[0-9]{1,10}), -?[0-9]{1,10}, -?[0-9]{1,10}", error)
                if match and int(match[2]) < int(match[1]):
                    status = "wood_shortfall"
            latest[player] = (turn, ref, status)
            counts["market_" + status] += 1
        elif cmd == "trade":
            counts["trade_queued" if ok else "trade_rejected"] += 1
            if ok:
                continue
            if error != "you need a market to trade":
                shortage = _gold_shortfall(args, error)
                if shortage:
                    price, balance = shortage
                    counts["trade_gold_shortfall"] += 1
                    if balance < price:
                        counts["trade_gold_below_one_lot"] += 1
                    key = player, turn, args["good"], args["qty"]
                    if key in gold_refusals:
                        counts["trade_gold_repeat"] += 1
                        if gold_refusals[key] == error:
                            counts["trade_gold_repeat_unchanged"] += 1
                    gold_refusals[key] = error
                continue
            counts["market_required"] += 1
            if args.get("good") == "wood" and type(args.get("qty")) is int and args["qty"] > 0:
                counts["market_required_buying_wood"] += 1
            status = "none"
            if player in latest:
                prior_turn, prior, status = latest[player]
                if status == "queued":
                    if prior in executed:
                        status = "execution_ok" if executed[prior] else "execution_failed"
                    else:
                        status = "pending" if turn == prior_turn else "execution_unknown"
            counts["previous_market_" + status] += 1
    if index < 0:
        raise ValueError("empty referee log")
    counts["inputs_without_submission"] = len(inputs) - len(submissions)
    if legacy_adjacent:
        counts["legacy_matches"] = 1
        counts["legacy_adjacent_submissions"] = len(submissions)
    else:
        counts["queued_without_execution"] = sum(r["ok"] for r in submissions.values()) - len(executed)
    return counts


def main(argv=None):
    parser = Parser(prog="python3 -m eval.market_trace", description=__doc__)
    parser.add_argument("--legacy-adjacent", action="store_true",
                        help="Bench-v2 unindexed submissions only, with no execution attribution")
    parser.add_argument("logs", nargs="+", help="One referee JSONL per match, all of the same schema")
    args = parser.parse_args(argv)

    def report():
        total = Counter()
        for path in args.logs:
            with open(path, "rb") as stream:
                rows = (json.loads(line) for line in stream if line.strip())
                total.update(summarize(rows, legacy_adjacent=args.legacy_adjacent))
        return dict(total)

    run_cli(report, "market_trace")


if __name__ == "__main__":
    main()
