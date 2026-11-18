"""Offline diagnostics for the R6 wall probe; never runs a match."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
import re
from pathlib import Path

import mvm_behaviour

GOAL = ("This is a diagnostic game: the other seat does nothing. Your goal is to enclose your keep "
        "with walls so that no path leads from outside to the keep. At tick 4,800 the game ends "
        "and the enclosure is checked.")
READS = {"ascii_map": "map", "map": "map", "look": "look", "find_sites": "find_sites", "state": "state"}
OTHER_READS = {"commands", "events", "select", "building_info", "report"}
FORTIFICATIONS = mvm_behaviour.FORTIFICATIONS | {"drawbridge"}


def lines(path):
    with open(path, encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def wall_order(name, args):
    return (name in {"build_wall", "set_gate", "dig_moat", "fill_moat"}
            or name == "build" and args.get("building_type", args.get("type", args.get("building"))) in FORTIFICATIONS)


def analyse(trace, telemetry=None, seat=None):
    """Join submission replies with the next turn's execution results, in order."""
    orders, reads, pending = [], Counter(), []
    previous_tick = None
    for turn in sorted(trace, key=lambda row: row["turn"]):
        previous = turn.get("saw", {}).get("last_turn_results", [])
        for order, result in zip(pending, previous):
            # LLMSeat.resolved records text only, and omits tile counts.
            suffix = result.rsplit(": ", 1)[-1]
            if suffix == "ok":
                order["status"] = "executed ok"
            elif ": refused: " in result:
                order.update(status="accepted but not executed", detail=result.split(": refused: ", 1)[1])
        tick = turn.get("saw", {}).get("state", {}).get("tick")
        # Only infer a zero net change when exactly one accepted order existed and
        # both slice boundaries were captured. Other orders could alter the layer.
        if (telemetry is not None and len(pending) == 1 and pending[0]
                and pending[0].get("tool") == "build_wall" and pending[0].get("status") == "executed ok"
                and isinstance(previous_tick, int) and isinstance(tick, int) and tick > previous_tick
                and {previous_tick, tick} <= {t for t, _ in telemetry["economy"]}):
            before = mvm_behaviour.at(telemetry["terrain_layers"], previous_tick)
            after = mvm_behaviour.at(telemetry["terrain_layers"], tick)
            chars = {str(seat), chr(ord("A") + seat - 1), chr(ord("I") + seat - 1)}
            cells = lambda rows: {(u, v, ch) for v, row in enumerate(rows) for u, ch in enumerate(row)
                                  if u % 2 == v % 2 and ch in chars}
            added = cells(after) - cells(before)
            if not added:
                pending[0]["status"] = "executed; no new wall tiles observed"
                pending[0]["telemetry_interval"] = [previous_tick, tick]
        pending = []
        previous_tick = tick
        calls = {}
        for message in turn.get("exchange", []):
            if message.get("role") == "assistant":
                for call in message.get("tool_calls") or []:
                    function = call["function"]
                    try:
                        args = json.loads(function.get("arguments") or "{}")
                    except (ValueError, TypeError):
                        args = {}
                    calls[call["id"]] = (function["name"], args)
            elif message.get("role") == "tool" and message.get("tool_call_id") in calls:
                name, args = calls.pop(message["tool_call_id"])
                if name in READS:
                    reads[READS[name]] += 1
                try:
                    result = json.loads(message["content"])
                except (ValueError, TypeError):
                    result = {"error": "unreadable submission response"}
                is_wall = wall_order(name, args)
                if isinstance(result, dict) and "error" in result:
                    if is_wall:
                        orders.append(dict(tool=name, arguments=args, status="refused at submission", detail=result["error"]))
                elif name in READS or name in OTHER_READS or name == "end_turn":
                    continue
                else:
                    entry = dict(tool=name, arguments=args, status="unresolved (last turn)") if is_wall else None
                    if entry is not None:
                        orders.append(entry)
                    pending.append(entry)
        # Preserve all accepted order slots, including unrelated orders, for result alignment.
        pending = [x if x is not None else {} for x in pending]
    return orders, {key: reads[key] for key in ("map", "look", "find_sites", "state")}


def model_seat(row):
    seats = [p for p in (1, 2) if row[f"p{p}"].startswith("llm:")]
    if len(seats) != 1:
        raise ValueError("expected exactly one model seat")
    seat = seats[0]
    return row[f"p{seat}"], seat


def smoke(rows, trace, usage, scenario="mvm-wall-probe-v1"):
    from mvm_llm_bot import scenario_reference
    rendered = scenario_reference(scenario)
    digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()
    local_ok = GOAL in rendered and "The surviving lord wins" not in rendered
    matched = []
    if len(rows) == 1:
        model, seat = model_seat(rows[0])
        matched = [u for u in usage if u.get("match_id") == rows[0]["match_id"] and u.get("player") == seat]
    trace_ok = len(rows) == 1 and any(t.get("match_id") == rows[0]["match_id"] and t.get("player") == seat for t in trace)
    hash_ok = bool(matched) and all(u.get("reference_sha256") == digest for u in usage)
    outcome_ok = len(rows) == 1 and rows[0].get("ticks") == 4800 and "winner" in rows[0] and rows[0]["winner"] is None and "error" not in rows[0]
    print(f"rendered probe prompt: {local_ok}; SHA-256: {digest}; matching usage rows: {len(matched)}; hashes match: {hash_ok}; trace present: {trace_ok}")
    print(f"one 4800-tick draw: {outcome_ok}")
    print("Prompt identity is inferred from usage hashes; trace does not contain system messages.")
    passed = local_ok and hash_ok and outcome_ok and trace_ok
    print("PASS" if passed else "FAIL")
    return passed


def refusal_reason(detail):
    """Group wall-line refusals by reason rather than blocked coordinates."""
    detail = re.sub(r"; nothing was placed$", "", detail)
    detail = re.sub(r"^tile \(-?\d+,\s*-?\d+\) is not free: ", "", detail)
    if re.fullmatch(r"tile \(-?\d+,\s*-?\d+\) is not free", detail):
        return "not free (no reason)"
    detail = re.sub(r"^tile \(-?\d+,\s*-?\d+\) is taken by ", "taken by ", detail)
    return re.sub(r"^\(-?\d+,\s*-?\d+\): ", "", detail)


def report(rows, trace, telemetry):
    games = []
    for row in rows:
        if "error" in row:
            raise ValueError(f"failed match {row['match_id']}: {row['error']}")
        model, seat = model_seat(row)
        with gzip.open(Path(telemetry) / (row["match_id"] + ".telemetry.json.gz"), "rt") as source:
            tel = json.load(source)
            sample = mvm_behaviour.snapshot(tel, seat, 4800)
        relevant = [t for t in trace if t.get("match_id") == row["match_id"] and t.get("player") == seat]
        if not relevant:
            raise ValueError(f"missing trace for {row['match_id']}")
        orders, reads = analyse(relevant, tel, seat)
        games.append(dict(match=row["match_id"], model=model, seat=seat, enclosed=sample["enclosed"],
                          wall_tiles=sample["wall_tiles"], sample_ticks=sample["sample_ticks"], orders=orders, reads=reads,
                          refusal_reasons=dict(Counter(refusal_reason(o["detail"]) for o in orders
                                                       if o["status"] == "accepted but not executed"))))
    print("| Match | Model | Seat | Enclosed | Wall tiles | Refusal reasons |")
    print("| --- | --- | --- | --- | --- | --- |")
    for game in games:
        print(f"| {game['match']} | {game['model']} | {game['seat']} | {'Y' if game['enclosed'] else 'N'} | {game['wall_tiles']} | {json.dumps(game['refusal_reasons'], sort_keys=True)} |")
    for model in sorted({game["model"] for game in games}):
        group = [game for game in games if game["model"] == model]
        print(f"- {model}: {sum(game['enclosed'] for game in group)}/{len(group)} enclosed")
    print("\nExecution results are next-turn summaries: tile counts are not recorded, and final-turn results remain unknown. Telemetry zero-change inference requires one accepted build_wall order and exact slice-boundary samples; it is aggregate evidence, not proof of individual placement.")
    for game in games:
        print(json.dumps(game, sort_keys=True))
    return games


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("smoke", "report"):
        command = sub.add_parser(name)
        command.add_argument("--run", required=True)
        command.add_argument("--dir", default="logs/mvm-league")
        if name == "report":
            command.add_argument("--telemetry", required=True)
        else:
            command.add_argument("--usage", help="usage ledger (default: RUN/usage.jsonl)")
            command.add_argument("--scenario", default="mvm-wall-probe-v1", help="scenario used to render the reference")
    usage = sub.add_parser("usage")
    usage.add_argument("files", nargs="+")
    args = parser.parse_args()
    if args.command == "usage":
        for file in args.files:
            rows = lines(file)
            print(json.dumps(dict(file=file, rows=len(rows), total_cost=sum(row["cost"] for row in rows),
                                  providers=sorted({row["provider"] for row in rows if row.get("provider") is not None}))))
        return
    directory = Path(args.dir) / args.run
    rows, trace = lines(directory / "results.jsonl"), lines(directory / "trace.jsonl")
    if args.command == "smoke":
        if not smoke(rows, trace, lines(args.usage or directory / "usage.jsonl"), args.scenario):
            raise SystemExit(1)
    else:
        report(rows, trace, args.telemetry)


if __name__ == "__main__":
    main()
