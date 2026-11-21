#!/usr/bin/env python3
"""Offline R11 synthetic audit, reporting, schedule and source-boundary checks."""
import gzip
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import mvm_behaviour_check
import mvm_r11_report as report
from mvm_r2_analysis import sign_test

SOL = "llm:codex/gpt-6.1-sol"
TERRA = "llm:codex/gpt-6.1-terra"


def schedules():
    directory = ROOT / "tools/schedules"
    full = json.loads((directory / "r11-ts.json").read_text())
    lanes = [json.loads((directory / f"r11-ts-{lane}.json").read_text()) for lane in ("a", "b")]
    assert len(full) == 16 and all(len(lane) == 8 for lane in lanes)
    assert lanes[0] + lanes[1] == full
    assert {row["seed"] for row in lanes[0]} == set(range(4, 8))
    assert {row["seed"] for row in lanes[1]} == set(range(8, 12))
    assert len({row["match_id"] for row in full}) == 16
    pilot = json.loads((directory / "r10-pilot.json").read_text())
    assert {row["seed"] for row in full}.isdisjoint(row["seed"] for row in pilot)
    for seed in range(4, 12):
        unit = f"r11-ts-s{seed}-sol-terra"
        for suffix, p1, p2 in (("a", SOL, TERRA), ("b", TERRA, SOL)):
            matches = [row for row in full if row["match_id"] == f"{unit}-{suffix}"]
            assert matches == [dict(match_id=f"{unit}-{suffix}", unit_id=unit, seed=seed,
                                    scenario="mvm-ltn-std-v2", p1=p1, p2=p2)]


def report_checks():
    # Pair 4: two draws, pair 5: Terra win plus draw, pair 6: two Sol wins.
    rows = []
    for seed, winners in ((4, (None, None)), (5, (2, None)), (6, (1, 2))):
        for suffix, winner, p1, p2 in (("a", winners[0], SOL, TERRA), ("b", winners[1], TERRA, SOL)):
            rows.append(dict(match_id=f"fixture-s{seed}-{suffix}", seed=seed, p1=p1, p2=p2,
                             winner=winner, reason="lord health", ticks=100))
    records = report.analyze(rows)
    pairs = {r["seed"]: r["terra_score"] for r in records if r["type"] == "PAIR"}
    assert pairs == {4: 1, 5: 1.5, 6: 0}, pairs
    stats = next(r for r in records if r["type"] == "SIGN_TEST")
    assert (stats["non_tied"], stats["positives"], stats["negatives"]) == (2, 1, 1)
    assert stats["p_value"] == sign_test(1, 1) and stats["conclusion"] == "not separated"
    for bad in (rows[:-1], rows + [dict(rows[0])], rows[:1] + [dict(rows[1], error="failed")] + rows[2:],
                rows[:1] + [dict(rows[1], p1="other")] + rows[2:]):
        try:
            report.analyze(bad)
        except ValueError:
            continue
        raise AssertionError("invalid result set accepted")
    # Exercise the imported R10 checkpoint reporting path on synthetic telemetry.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); logs = root / "logs"; logs.mkdir(); tel = root / "tel"; tel.mkdir()
        terrain, buildings = mvm_behaviour_check.make()
        units = [[1, "lord", 1, 0, 0, 100], [2, "lord", 2, 0, 0, 100]]
        telemetry = {"buildings": [[0, buildings]], "terrain_layers": [[0, terrain]],
                     "economy": [[0, {"1": {"population": 10, "gold": 20}, "2": {"population": 11, "gold": 21}}]],
                     "frames": [[0, units], [100, units]], "building_hp": [[0, [[1,100,100],[2,100,100]]]]}
        for row in rows:
            match = row["match_id"]
            entry = dict(kind="slice", slice=0, ticks_run=100, fingerprint="x",
                         match_over=dict(reason=row["reason"], winner=row["winner"]))
            (logs / (match + ".jsonl")).write_text(json.dumps(entry) + "\n")
            with gzip.open(tel / (match + ".telemetry.json.gz"), "wt") as f:
                json.dump(telemetry, f)
        failure = dict(rows[0], error="lost game")
        output = report.build_report([failure] + rows, tel, logs)
        sides = [r for r in output if r["type"] == "SIDE"]
        assert len(sides) == 12 and all(s["at_4800"] is None and s["end"] is not None for s in sides)
        errors = next(r for r in output if r["type"] == "ERRORS")
        assert errors["count"] == 1
        assert rows[0]["match_id"] in json.dumps(errors)
        try:
            report.build_report([failure] + rows[1:], tel, logs)
        except ValueError:
            pass
        else:
            raise AssertionError("unrecovered error accepted")


def audit_checks():
    import mvm_r11_audit as audit
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); logs = root / "logs"; logs.mkdir(); tel = root / "tel"; tel.mkdir()
        match = "synthetic"
        frames = [[0, [[1, "lord", 1, 2, 3, 100], [2, "lord", 2, 8, 9, 100]]],
                  [100, [[1, "lord", 1, 2, 3, 100], [2, "lord", 2, 8, 9, 80]]]]
        with gzip.open(tel / (match + ".telemetry.json.gz"), "wt") as f:
            json.dump({"frames": frames}, f)
        entries = [dict(kind="start", tick_budget=100),
                   dict(kind="end_turn", player=1), dict(kind="end_turn", player=1),
                   dict(kind="end_turn", player=1), dict(kind="end_turn", player=2),
                   dict(kind="command", player=1, cmd="attack", tick=5, result={"ok": True}),
                   dict(kind="command", player=1, cmd="attack_building", tick=5,
                        result={"ok": False, "error": "target is not a visible enemy unit"})]
        (logs / (match + ".jsonl")).write_text("".join(json.dumps(e) + "\n" for e in entries))
        def call(name, index):
            return {"id": str(index), "function": {"name": name, "arguments": "{}"}}
        camera = "target is not a visible enemy unit"
        traces = [dict(match_id=match, player=1, turn=0, saw={}, exchange=[dict(role="assistant", tool_calls=[call("build_wall", 1), call("build_wall", 2), call("attack", 3), call("attack_building", 4)])]),
                  dict(match_id=match, player=1, turn=1, saw={"last_turn_results": ["build_wall {}: ok", "build_wall {}: refused: not enough stone", "attack {}: ok", "attack_building {}: refused: " + camera]}, exchange=[]),
                  dict(match_id=match, player=2, turn=0, saw={}, exchange=[])]
        result = dict(match_id=match, p1=SOL, p2=TERRA, winner=1, reason="lord health", ticks=100)
        records = audit.build_report([result], traces, tel, logs)
        sides = {r["seat"]: r for r in records if r["type"] == "SIDE"}
        assert (sides[1]["wall"]["sent"], sides[1]["wall"]["accepted"], sides[1]["wall"]["refused"]) == (2, 1, 1)
        assert sides[1]["wall"]["reasons"] == {"not enough stone": 1}
        assert (sides[1]["attack"]["sent"], sides[1]["attack"]["accepted"], sides[1]["attack"]["refused"]) == (2, 1, 1)
        assert sides[1]["camera_refusals"] == 1 and sides[2]["camera_refusals"] == 0
        assert sides[1]["model_turns"] == 2 and sides[2]["model_turns"] == 1
        assert sides[1]["slices"] == 3 and sides[2]["slices"] == 1
        seat = next(r for r in records if r["type"] == "SEAT" and r["seat"] == 1)
        assert seat["median_model_turns"] == 2
        parse_error = 'Expecting property name enclosed in double quotes: line 1 column 2 (char 1)'
        bad_call = call("attack", 5)
        parse_trace = dict(match_id=match, player=2, turn=1, saw={}, exchange=[
            dict(role="assistant", tool_calls=[bad_call]),
            dict(role="tool", tool_call_id="5", content=json.dumps({"error": parse_error}))])
        parsed = audit.build_report([result], traces + [parse_trace], tel, logs)
        parsed_side = next(r for r in parsed if r["type"] == "SIDE" and r["seat"] == 2)
        assert parsed_side["argument_parse_errors"] == {parse_error: 1}
        assert parse_error not in next(r for r in parsed if r["type"] == "INTEGRITY")["unknown_refusals"]
        assert not audit.is_argument_parse_error('unexpected: line 1 column 2 (char 1)')
        assert next(r for r in records if r["type"] == "INTEGRITY")["ok"]
        broken = audit.build_report([dict(result, winner=2)], traces, tel, logs)
        integrity = next(r for r in broken if r["type"] == "INTEGRITY")
        assert not integrity["ok"] and integrity["mismatches"][0]["match"] == match
        broken_reason = audit.build_report([dict(result, reason="lord dead")], traces, tel, logs)
        integrity = next(r for r in broken_reason if r["type"] == "INTEGRITY")
        assert not integrity["ok"] and integrity["mismatches"][0]["match"] == match


def source_boundary():
    subprocess.run(["git", "diff", "--quiet", "cc6b071", "--", "bridge/", "tools/mvm_bots.py",
                    "tools/mvm_llm_bot.py", "tools/codex_relay.py", "tools/mvm_league.py"],
                   cwd=ROOT, check=True)


def main():
    schedules()
    report_checks()
    audit_checks()
    source_boundary()
    print("MVM_R11_CHECK PASS")


if __name__ == "__main__":
    main()
