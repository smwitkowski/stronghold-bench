"""Deterministic F3 analysis from saved league results, referee logs and LLM traces."""
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def counts(counter):
    return ", ".join(f"{k}: {counter[k]}" for k in sorted(counter)) or "—"


def cell(value):
    return str(value).replace("|", r"\|").replace("\n", " ")


def table(headers, rows):
    return "\n".join(["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"] +
                     ["| " + " | ".join(cell(x) for x in row) + " |" for row in rows])


def analyze(runs, usage_path=None):
    seats = []
    seen = set()
    for directory in map(Path, runs):
        latest = {r["match_id"]: r for r in read_jsonl(directory / "results.jsonl")}
        traces = read_jsonl(directory / "trace.jsonl")
        usage = read_jsonl(Path(usage_path) if usage_path else directory / "usage.jsonl")
        for match_id, result in sorted(latest.items()):
            if match_id in seen:
                raise ValueError(f"duplicate match id: {match_id}")
            seen.add(match_id)
            if result.get("error") or not result.get("reason"):
                raise ValueError(f"{match_id}: match did not finish")
            log = read_jsonl(directory / "logs" / (match_id + ".jsonl"))
            for player in (1, 2):
                policy = result[f"p{player}"]
                if not policy.startswith("llm:"):
                    continue
                model = policy[4:]
                entries = [e for e in log if e.get("kind") == "command" and e.get("player") == player]
                commands, buildings, walls, engines, recruits, settings = (Counter() for _ in range(6))
                accepted = refused = execution_cap = 0
                for e in entries:
                    outcome = e.get("result") or {}
                    if outcome.get("ok") is not True:
                        refused += 1
                        execution_cap += "order cap" in str(outcome.get("error", "")).lower()
                        continue
                    accepted += 1
                    name, args = e["cmd"], e.get("args") or {}
                    commands[name] += 1
                    if name == "build": buildings[args["building"]] += 1
                    if name == "build_wall" and args.get("kind", "wall") in ("wall", "low_wall"):
                        walls[args.get("kind", "wall")] += max(abs(args["x2"] - args["x1"]), abs(args["y2"] - args["y1"])) + 1
                    if name == "build_siege": engines[args["engine"]] += 1
                    if name == "recruit": recruits[args["unit"]] += args.get("count", 1)
                    if name in ("set_tax", "set_rations"): settings[f"{name}={args['level']}"] += 1
                submission_cap = submission_refused = 0
                for tr in traces:
                    if tr.get("match_id") != match_id or tr.get("player") != player or tr.get("model") != model:
                        continue
                    calls = {}
                    for message in tr.get("exchange", []):
                        if message.get("role") == "assistant":
                            for call in message.get("tool_calls") or []:
                                calls[call["id"]] = call.get("function", {}).get("name")
                        elif message.get("role") == "tool":
                            try: response = json.loads(message.get("content", ""))
                            except (ValueError, TypeError): continue
                            if isinstance(response, dict) and response.get("error") and calls.get(message.get("tool_call_id")) not in (None, "end_turn", "state", "look", "events", "ascii_map", "select", "find_sites", "building_info", "report", "commands"):
                                submission_refused += 1
                                submission_cap += "order cap" in str(response["error"]).lower()
                matching = [u for u in usage if u.get("match_id") == match_id and u.get("player") == player and u.get("model") == model]
                if not matching: raise ValueError(f"{match_id} {model} seat {player}: no usage records")
                cost = sum((Decimal(str(u["cost"])) for u in matching), Decimal(0))
                winner = result.get("winner")
                winner_model = result.get(f"p{winner}", "draw") if winner in (1, 2) else "draw"
                winner_model = winner_model.removeprefix("llm:")
                seats.append(dict(match=match_id, model=model, player=player, winner=winner_model, won=winner == player,
                    reason=result["reason"], ticks=result["ticks"], commands=commands, buildings=buildings,
                    walls=walls, engines=engines, recruits=recruits, settings=settings, accepted=accepted,
                    execution_refused=refused, submission_refused=submission_refused,
                    submission_cap=submission_cap, execution_cap=execution_cap, cost=cost))
    if not seats: raise ValueError("no model seats in supplied runs")
    return seats


def render(seats):
    grouped = defaultdict(list)
    for seat in seats: grouped[seat["model"]].append(seat)
    def merge(group, key):
        c = Counter()
        for s in group: c.update(s[key])
        return c
    rows = []
    for model, group in sorted(grouped.items()):
        buildings = merge(group, "buildings")
        towers = sum(n for name, n in buildings.items() if "tower" in name or name == "defense_turret")
        gates = sum(n for name, n in buildings.items() if "gatehouse" in name)
        rows.append([model, len({s["match"] for s in group}), len({s["match"] for s in group if s["won"]}), counts(buildings), counts(merge(group, "walls")), towers, gates,
                     counts(merge(group, "engines")), counts(merge(group, "recruits")), counts(merge(group, "commands")),
                     f"{sum(s['submission_cap'] for s in group)} submission; {sum(s['execution_cap'] for s in group)} execution",
                     f"${sum((s['cost'] for s in group), Decimal(0)):.6f}"])
    aggregate = table(["Model", "Matches", "Wins", "Buildings", "Wall tiles requested", "Towers", "Gatehouses", "Engines", "Recruits", "Commands used", "Order-cap refusals", "Cost"], rows)
    detail = []
    for s in sorted(seats, key=lambda x:(x["match"], x["player"])):
        detail.append([s["match"], s["model"], s["player"], s["winner"], s["reason"], s["ticks"], counts(s["commands"]), counts(s["buildings"]), counts(s["walls"]), counts(s["engines"]), counts(s["recruits"]), counts(s["settings"]), s["accepted"], f"{s['submission_refused']} submission; {s['execution_refused']} execution", f"{s['submission_cap']} submission; {s['execution_cap']} execution", f"${s['cost']:.6f}"])
    per_match = table(["Match", "Model", "Seat", "Winner", "Reason", "Ticks", "Executed commands", "Buildings", "Wall tiles requested", "Engines", "Recruits", "Tax/rations", "Accepted", "Refused", "Order-cap refusals", "Cost"], detail)
    return aggregate, per_match


def writeup(doc, seats):
    text = Path(doc).read_text()
    found = re.search(r"^## Full-surface LLM matches \(F3\)\s*$", text, re.M)
    if not found: return ["missing Full-surface LLM matches (F3) section"]
    section = text[found.end():]
    end = re.search(r"^## ", section, re.M)
    if end: section = section[:end.start()]
    errors = []
    if render(seats)[0] not in section: errors.append("per-model table differs")
    paragraphs = re.split(r"\n\s*\n", section)
    for match in sorted({s["match"] for s in seats}):
        group = [s for s in seats if s["match"] == match]
        total = sum(s["submission_cap"] + s["execution_cap"] for s in group)
        valid = False
        for p in paragraphs:
            if match not in p or group[0]["winner"].lower() not in p.lower(): continue
            reason = group[0]["reason"].lower()
            term = "lord" if "lord" in reason else "score|tick cap"
            if not re.search(term, p, re.I): continue
            if not re.search(rf"(?:order[- ]cap[^\n.]*\b{total}\b|\b{total}\b[^\n.]*order[- ]cap)", p, re.I): continue
            valid = True
        if not valid: errors.append(f"{match}: paragraph missing winner, reason, or order-cap refusals ({total})")
    return errors


def self_test():
    """Exercise aggregation and write-up checking with generated run files."""
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "logs").mkdir()
        def save(path, rows):
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        match = {"match_id": "fixture-a", "p1": "llm:alpha", "p2": "llm:beta", "winner": 1,
                 "reason": "lord death", "ticks": 200, "slices": 1}
        save(root / "results.jsonl", [match])
        def command(player, name, args, result=None):
            return {"kind": "command", "player": player, "cmd": name, "args": args, "result": result or {"ok": True}}
        save(root / "logs/fixture-a.jsonl", [command(1, "build", {"building": "hovel"}),
             command(1, "build_wall", {"x1": 1, "y1": 1, "x2": 1, "y2": 3}),
             command(1, "recruit", {"unit": "archer", "count": 3}),
             command(1, "set_tax", {"level": 1}), command(2, "build", {"building": "round_tower"}),
             command(2, "move", {}, {"ok": False, "error": "order cap exceeded"})])
        trace = {"match_id": "fixture-a", "player": 1, "model": "alpha", "exchange": [
            {"role": "assistant", "tool_calls": [{"id": "c", "function": {"name": "build"}}]},
            {"role": "tool", "tool_call_id": "c", "content": json.dumps({"error": "order cap exceeded"})}]}
        save(root / "trace.jsonl", [trace])
        save(root / "usage.jsonl", [{"match_id": "fixture-a", "player": 1, "model": "alpha", "cost": .01},
                                   {"match_id": "fixture-a", "player": 2, "model": "beta", "cost": .02}])
        seats = analyze([root])
        shared = root / "shared-ledger.jsonl"
        (root / "usage.jsonl").rename(shared)
        assert analyze([root], shared) == seats
        assert seats[0]["walls"]["wall"] == 3 and seats[0]["recruits"]["archer"] == 3
        assert seats[0]["submission_cap"] == 1 and seats[1]["execution_cap"] == 1
        aggregate, detail = render(seats)
        assert "round_tower: 1" in aggregate and "set_tax=1: 1" in detail
        doc = root / "doc.md"
        doc.write_text("## Full-surface LLM matches (F3)\n\n" + aggregate +
                       "\n\nfixture-a: alpha won by lord death, with 2 order-cap refusals.\n")
        assert not writeup(doc, seats)
        doc.write_text(doc.read_text().replace("2 order-cap", "1 order-cap"))
        assert writeup(doc, seats)
        return aggregate, detail
