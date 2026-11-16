"""Offline referee catalog validation and league smoke audit."""
import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
from mvm_commands import catalog, accepted_order


def offline_catalog(scenario):
    """Load registered signatures and Game methods from source without starting a server."""
    source = ast.parse((ROOT / "bridge/server.py").read_text())
    game_tree = ast.parse((ROOT / "bridge/real_game.py").read_text())
    game_class = next(n for n in game_tree.body if isinstance(n, ast.ClassDef) and n.name == "Game")
    methods = []
    for node in game_class.body:
        if isinstance(node, ast.FunctionDef):
            node.decorator_list = []
            node.returns = None
            for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                arg.annotation = None
            node.body = [ast.Pass()]
            methods.append(node)
    game_class = ast.ClassDef(name="Game", bases=[], keywords=[], body=methods, decorator_list=[])
    ns = {}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[game_class], type_ignores=[])), "real_game.py", "exec"), ns)
    registered = {}
    def command(*args, **kwargs):
        def deco(fn):
            registered[fn.__name__] = fn
            return fn
        return deco
    nodes = []
    def collect(body):
        for node in body:
            if isinstance(node, ast.FunctionDef) and any(isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "command" for d in node.decorator_list):
                nodes.append(node)
            elif isinstance(node, ast.If) and "LEVEL" in ast.unparse(node.test):
                enabled = eval(compile(ast.Expression(node.test), "server.py", "eval"),
                               {"LEVEL": scenario.get("sdk_level", 1), "MVM": bool(scenario.get("mvm")), "scenario": scenario})
                collect(node.body if enabled else node.orelse)
            elif isinstance(node, ast.If) and ast.unparse(node.test) == "VIEW":
                collect(node.body if bool(scenario.get("parity")) and scenario["parity"].get("view", True) else node.orelse)
    collect(source.body)
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), "server.py", "exec"), {"command": command})
    game = ns["Game"].__new__(ns["Game"])
    # Reproduce instance data attributes, including names also registered as reads.
    original_game = ast.parse((ROOT / "bridge/real_game.py").read_text())
    original_class = next(n for n in original_game.body if isinstance(n, ast.ClassDef) and n.name == "Game")
    init = next(n for n in original_class.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    attributes = {n.attr for n in ast.walk(init) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self" and isinstance(n.ctx, ast.Store)}
    for name in attributes & registered.keys():
        setattr(game, name, [] if name == "events" else None)
    return catalog(scenario, registered, game), registered, game


def validate_schema(schema):
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert set(schema["required"]) <= set(schema["properties"])
    assert not set(schema["properties"]) & {"player", "tribe", "tribe_id"}
    def check(prop):
        assert set(prop) <= {"type", "items", "description", "minItems", "maxItems"}
        if "minItems" in prop or "maxItems" in prop:
            assert prop.get("minItems") == prop.get("maxItems") == 2
        typ = prop["type"]
        types = typ if isinstance(typ, list) else [typ]
        assert all(t in {"integer", "string", "boolean", "array", "null"} for t in types)
        if "array" in types:
            check(prop["items"])
    for prop in schema["properties"].values():
        check(prop)


def check_catalogs():
    from mvm_llm_bot import schemas
    from mvm_commands import SIEGE_ECONOMY_COMMANDS
    server_tree = ast.parse((ROOT / "bridge/server.py").read_text())
    referee = next(n for n in server_tree.body if isinstance(n, ast.ClassDef) and n.name == "MatchReferee")
    gate = next(n.value for n in referee.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SIEGE_ECONOMY_COMMANDS" for t in n.targets))
    assert set(ast.literal_eval(gate.args[0])) == SIEGE_ECONOMY_COMMANDS, "referee gate differs from catalog gate"
    bot_tree = ast.parse((ROOT / "tools/mvm_llm_bot.py").read_text())
    assert not any(isinstance(n, (ast.Assign, ast.AnnAssign)) and any(isinstance(t, ast.Name) and t.id == "TOOLS" for t in (n.targets if isinstance(n, ast.Assign) else [n.target])) for n in ast.walk(bot_tree)), "hand-written TOOLS table"
    for name in ("mvm-ltn-v3", "mvm-ltn-peace-v3", "mvm-ltn-peace-v4", "mvm-ltn-std-v1", "mvm-rush-v4"):
        scenario = json.loads((ROOT / "bridge/scenarios" / (name + ".json")).read_text())
        entries, registered, game = offline_catalog(scenario)
        names = {e["name"] for e in entries}
        expected = {n for n in registered if accepted_order(n, scenario, registered, game)} | {"look", "events", "ascii_map", "select", "end_turn", "commands"}
        assert names == expected and len(names) == len(entries)
        assert {t["function"]["name"] for t in schemas(entries)} == names
        for entry in entries:
            for prop in entry["parameters"]["properties"].values():
                if prop.get("items", {}).get("type") == "array":
                    assert prop["items"].get("minItems") == prop["items"].get("maxItems") == 2
            assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", entry["name"])
            validate_schema(entry["parameters"])
        print(f"{name}: {len(entries)} tools")
    print("MVM-LLM-TOOLS PASS")


def read_jsonl(path):
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def smoke(directory, usage_path):
    import mvm_replay
    errors = []
    rows = read_jsonl(directory / "results.jsonl")
    if not rows:
        errors.append("no matches in results.jsonl")
    if not usage_path:
        errors.append("usage ledger required via --usage or MVM_LLM_USAGE")
        usage = []
    else:
        usage = read_jsonl(Path(usage_path))
    key = (directory / "log.key").read_text().strip().encode()
    if not key:
        raise ValueError("empty log.key")
    latest = {row["match_id"]: row for row in rows}
    seats_to_audit = set()
    for row in latest.values():
        match_id = row["match_id"]
        seats = [(p, row[f"p{p}"][4:]) for p in (1, 2) if row[f"p{p}"].startswith("llm:")]
        if not seats:
            errors.append(f"{match_id}: no model seat")
            continue
        seats_to_audit.update((match_id, model, player) for player, model in seats)
        if row.get("error") or not row.get("reason"):
            errors.append(f"{match_id}: match did not finish: {row.get('error', 'no outcome')}")
        try:
            entries = read_jsonl(directory / "logs" / (match_id + ".jsonl"))
            mvm_replay.verify(entries, key)
            outcome = mvm_replay.slices(entries)[-1]["match_over"]
            if outcome.get("winner") != row.get("winner") or outcome.get("reason") != row.get("reason"):
                raise ValueError("signed outcome differs from result")
            for player, model in seats:
                commands = [e for e in entries if e.get("kind") == "command" and e.get("player") == player]
                ok = sum(e.get("result", {}).get("ok") is True for e in commands)
                refused = sum(e.get("result", {}).get("ok") is False for e in commands)
                print(f"{match_id} {model} seat {player}: accepted={ok} refused={refused}")
                if ok < 5:
                    errors.append(f"{match_id} {model} seat {player}: fewer than 5 accepted orders")
        except (OSError, ValueError, KeyError) as exc:
            errors.append(f"{match_id}: {exc}")
    import math
    for match_id, model, player in sorted(seats_to_audit):
        records = [r for r in usage if r.get("match_id") == match_id and r.get("model") == model and r.get("player") == player]
        if not records or any(type(r.get("cost")) not in (int, float) or not math.isfinite(r["cost"]) or r["cost"] < 0 for r in records):
            errors.append(f"{match_id} {model} seat {player}: missing or invalid ledger cost")
            continue
        print(f"{match_id} {model} seat {player}: ledger cost=${sum(r['cost'] for r in records):.6f} (includes retries)")
    for error in errors:
        print("F3-SMOKE FAIL: " + error)
    if errors:
        return 1
    print("F3-SMOKE PASS")
    return 0


def smoke_self_test():
    """Exercise signed outcome, completion, count and ledger failures without a game."""
    import contextlib
    import hashlib
    import hmac
    import io
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / "logs").mkdir()
        (directory / "log.key").write_text("test-key")
        usage = directory / "usage.jsonl"
        usage.write_text(json.dumps({"match_id": "match", "model": "test-model", "player": 1, "cost": 0.01}) + "\n")
        result = {"match_id": "match", "p1": "llm:test-model", "p2": "rush", "winner": 1, "reason": "tick cap"}
        (directory / "results.jsonl").write_text(json.dumps(result) + "\n")
        log = directory / "logs/match.jsonl"
        def write_log(count=5, outcome=None):
            records = [{"kind": "command", "player": 1, "result": {"ok": True}} for _ in range(count)]
            records.append({"kind": "slice", "slice": 0, "fingerprint": "abc", "match_over": outcome})
            prev = ""
            lines = []
            for seq, record in enumerate(records):
                entry = {"seq": seq, "prev": prev, **record}
                entry["mac"] = prev = hmac.new(b"test-key", json.dumps(entry, sort_keys=True).encode(), hashlib.sha256).hexdigest()
                lines.append(json.dumps(entry))
            log.write_text("\n".join(lines) + "\n")
        def run():
            with contextlib.redirect_stdout(io.StringIO()):
                return smoke(directory, str(usage))
        outcome = {"winner": 1, "reason": "tick cap"}
        write_log(outcome=outcome)
        assert run() == 0
        (directory / "results.jsonl").write_text(json.dumps({**result, "error": "retry"}) + "\n" + json.dumps(result) + "\n")
        assert run() == 0
        log.write_text(log.read_text().replace('"ok": true', '"ok": false', 1))
        assert run() == 1
        write_log(outcome=None)
        assert run() == 1
        write_log(count=4, outcome=outcome)
        assert run() == 1
        write_log(outcome={"winner": 2, "reason": "tick cap"})
        assert run() == 1
        write_log(outcome=outcome)
        usage.write_text(json.dumps({"match_id": "match", "model": "test-model", "player": 1}) + "\n")
        assert run() == 1
        usage.write_text("")
        assert run() == 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", type=Path)
    parser.add_argument("--usage")
    parser.add_argument("--table", nargs="+", type=Path)
    parser.add_argument("--writeup", nargs="+", type=Path, metavar="PATH")
    args = parser.parse_args()
    if args.table or args.writeup:
        from mvm_llm_analysis import analyze, render, writeup
        try:
            usage_path = args.usage or os.environ.get("MVM_LLM_USAGE")
            if args.table:
                aggregate, detail = render(analyze(args.table, usage_path))
                print("## Per model across all given runs\n\n" + aggregate + "\n\n## Per match\n\n" + detail)
                return 0
            if len(args.writeup) < 2:
                raise ValueError("--writeup requires DOC and at least one RUN")
            errors = writeup(args.writeup[0], analyze(args.writeup[1:], usage_path))
            for error in errors:
                print("F3-WRITEUP FAIL: " + error)
            if errors:
                return 1
            print("F3-WRITEUP PASS")
            return 0
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"F3-ANALYSIS FAIL: {exc}")
            return 1
    if args.smoke:
        try:
            return smoke(args.smoke, args.usage or os.environ.get("MVM_LLM_USAGE"))
        except (OSError, ValueError, KeyError) as exc:
            print(f"F3-SMOKE FAIL: {exc}")
            return 1
    check_catalogs()
    smoke_self_test()
    from mvm_llm_analysis import self_test
    self_test()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
