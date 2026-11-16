"""Audit standard-run turn views, behaviour compatibility, and scenario reference."""
import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path

import mvm_behaviour
import mvm_league
import mvm_llm_bot

FIELDS = {"gold_change_since_last_turn", "food_months_left", "population", "housing", "idle_peasants"}


def view(args):
    directory = mvm_league.run_dir(args)
    rows = mvm_league.read_jsonl(directory / "results.jsonl")
    traces = mvm_league.read_jsonl(directory / "trace.jsonl")
    results = {row["match_id"]: row for row in rows if "error" not in row}
    versions = set()
    expected = getattr(args, "expect_view", "2")
    valid_rows = bool(rows)
    for row in rows:
        seats = [str(p) for p in (1, 2) if row.get(f"p{p}", "").startswith("llm:")]
        if not seats or "error" in row:
            valid_rows = False
        for seat in seats:
            version = row.get("model_settings", {}).get(seat, {}).get("view_version")
            versions.add(version)
            valid_rows &= version == expected
    samples, complete, economy_count = {}, 0, 0
    for trace in traces:
        economy = trace.get("saw", {}).get("state", {}).get("economy")
        economy_count += isinstance(economy, dict)
        row = results.get(trace.get("match_id"))
        seat = trace.get("player")
        policy = row.get(f"p{seat}") if row and seat in (1, 2) else None
        if isinstance(economy, dict) and FIELDS <= economy.keys() and policy and policy.startswith("llm:"):
            complete += 1
            samples.setdefault(policy, economy)
    if expected == "1":
        print(f"LLM turn records: {len(traces)}; economy objects: {economy_count}")
    else:
        print(f"LLM turn records: {len(traces)}; complete economy: {complete}")
    for policy, sample in sorted(samples.items()):
        print(f"{policy}: {json.dumps(sample, sort_keys=True)}")
    print("view_version values: " + json.dumps(sorted(versions, key=str)))
    passed = len(traces) > 0 and valid_rows and (economy_count == 0 if expected == "1" else complete == len(traces))
    print("VIEW-LIVE " + ("PASS" if passed else "FAIL"))
    return 0 if passed else 1


def compare_behaviour(actual, saved):
    def indexed(rows):
        result = {}
        for row in rows:
            key = (row["match"], row["seat"])
            if key in result:
                raise ValueError(f"duplicate behaviour row {key}")
            result[key] = row
        return result
    a, b = indexed(actual), indexed(saved)
    if a.keys() != b.keys():
        print(f"R2C-BEHAVIOUR-DIFF row keys: actual={sorted(a)} saved={sorted(b)}")
        return 1
    if not a:
        print("R2C-BEHAVIOUR-DIFF no rows")
        return 1
    for key in sorted(a):
        for field in ("at_4800", "end"):
            if field not in a[key] or field not in b[key] or a[key][field] != b[key][field]:
                print(f"R2C-BEHAVIOUR-DIFF {key} {field}: actual={a[key].get(field)!r} saved={b[key].get(field)!r}")
                return 1
    print(f"R2C-BEHAVIOUR-SAME {len(a)}")
    return 0


def r2c_same(args):
    import sys
    from unittest.mock import patch
    output = io.StringIO()
    argv = ["mvm_behaviour.py", "--run", args.run, "--telemetry", args.telemetry, "--dir", args.dir]
    with patch.object(sys, "argv", argv), redirect_stdout(output):
        status = mvm_behaviour.main()
    if status:
        raise ValueError(f"behaviour measure failed: {status}")
    actual = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
    return compare_behaviour(actual, mvm_league.read_jsonl(Path(args.saved)))


def reference(args):
    rendered = mvm_llm_bot.scenario_reference(args.scenario)
    print("reference_version=" + hashlib.sha256(rendered.encode("utf-8")).hexdigest()[:12])
    print(f"peace={('peace_ticks_left' in rendered and 'During peace,' in rendered)} "
          f"draw={('At the tick cap, the match is a draw.' in rendered)}")
    for line in rendered.splitlines():
        if "cap" in line.lower() or "starting gold" in line.lower():
            print(line)
    return 0


def self_test():
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import patch
    economy = dict.fromkeys(FIELDS, 1)
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / "run"
        directory.mkdir()
        rows = [{"match_id": "m", "p1": "llm:model", "p2": "rush", "model_settings": {"1": {"view_version": "2"}}}]
        trace = [{"match_id": "m", "player": 1, "saw": {"state": {"economy": economy}}}]
        def write(name, values):
            (directory / name).write_text("".join(json.dumps(row) + "\n" for row in values))
        write("results.jsonl", rows)
        write("trace.jsonl", trace)
        args = SimpleNamespace(dir=tmp, run="run", telemetry=tmp, saved=str(directory / "saved.jsonl"))
        with redirect_stdout(io.StringIO()):
            assert view(args) == 0
            del economy["housing"]
            write("trace.jsonl", trace)
            assert view(args) == 1
            rows[0]["model_settings"]["1"]["view_version"] = "1"
            write("results.jsonl", rows)
            economy["housing"] = 1
            write("trace.jsonl", trace)
            assert view(args) == 1
            args.expect_view = "1"
            assert view(args) == 1
            trace[0]["saw"]["state"].pop("economy")
            write("trace.jsonl", trace)
            assert view(args) == 0
            rows[0]["model_settings"]["1"]["view_version"] = "2"
            write("results.jsonl", rows)
            assert view(args) == 1
            sample = {"match": "m", "seat": 1, "at_4800": {"gold": 2}, "end": {"gold": 3}}
            write("saved.jsonl", [sample])
            def measure():
                print(json.dumps(sample))
                return 0
            with patch.object(mvm_behaviour, "main", measure):
                assert r2c_same(args) == 0
                sample["end"] = {"gold": 4}
                assert r2c_same(args) == 1
    # Exercise the actual behaviour CLI with a short game and two sample times.
    import gzip
    import sys
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / "run"
        (directory / "logs").mkdir(parents=True)
        (directory / "log.key").write_text("key")
        (directory / "results.jsonl").write_text(json.dumps({"match_id": "m", "p1": "a", "p2": "b"}) + "\n")
        (directory / "logs" / "m.jsonl").write_text("")
        with gzip.open(Path(tmp) / "m.telemetry.json.gz", "wt") as output:
            json.dump({"economy": [[100, {}]]}, output)
        def fake_snapshot(tel, seat, tick):
            return {"sample": min(tick, tel["economy"][-1][0])}
        def run_behaviour(extra):
            output = io.StringIO()
            argv = ["mvm_behaviour.py", "--run", "run", "--dir", tmp, "--telemetry", tmp] + extra
            with patch.object(sys, "argv", argv), patch.object(mvm_behaviour.mvm_replay, "verify"), \
                 patch.object(mvm_behaviour.mvm_replay, "slices", return_value=[]), \
                 patch.object(mvm_behaviour, "snapshot", side_effect=fake_snapshot), \
                 patch.object(mvm_behaviour, "first_damage", return_value=None), redirect_stdout(output):
                assert mvm_behaviour.main() == 0
            return [json.loads(line) for line in output.getvalue().splitlines()]
        default = run_behaviour([])
        explicit = run_behaviour(["--at", "4800", "--at", "14400"])
        assert len(default) == len(explicit) == 2
        for old, new in zip(default, explicit):
            assert old["at_4800"] == new["at_4800"] == new["at_14400"] == new["end"] == {"sample": 100}
            assert {k: v for k, v in new.items() if k != "at_14400"} == old
    print("MVM-STD-CHECK PASS")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("view")
    p.add_argument("--run", required=True)
    p.add_argument("--expect-view", choices=("1", "2"), default="2")
    p.add_argument("--dir", default="logs/mvm-league")
    p.set_defaults(func=view)
    p = sub.add_parser("r2c-same")
    p.add_argument("--run", required=True)
    p.add_argument("--telemetry", required=True)
    p.add_argument("--saved", required=True)
    p.add_argument("--dir", default="logs/mvm-league")
    p.set_defaults(func=r2c_same)
    p = sub.add_parser("reference")
    p.add_argument("--scenario", required=True)
    p.set_defaults(func=reference)
    sub.add_parser("self-test").set_defaults(func=lambda args: self_test())
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
