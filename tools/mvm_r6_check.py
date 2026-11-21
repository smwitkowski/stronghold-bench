"""Offline checks for R6 schedules and probe reference compatibility."""
import json
import subprocess
import types
from collections import Counter
from pathlib import Path

import mvm_league
import mvm_llm_bot

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = ROOT / "bridge/scenarios"
SCHEDULES = ROOT / "tools/schedules"
GOAL = ("This is a diagnostic game: the other seat does nothing. Your goal is to enclose your keep with walls "
        "so that no path leads from outside to the keep. At tick 4,800 the game ends and the enclosure is checked.")


def check():
    source = subprocess.check_output(["git", "show", "4287405:tools/mvm_llm_bot.py"], cwd=ROOT, text=True)
    old = types.ModuleType("historical_mvm_llm_bot")
    old.__file__ = mvm_llm_bot.__file__
    exec(compile(source, old.__file__, "exec"), old.__dict__)
    for path in SCENARIOS.glob("*.json"):
        if path.stem in {"mvm-wall-probe-v1", "mvm-wall-probe-v2", "mvm-ltn-std-v2", "mvm-ltn-std-v2-smoke"}:
            continue
        try:
            expected = old.scenario_reference(path.stem)
        except (ValueError, KeyError, TypeError):
            continue
        assert mvm_llm_bot.scenario_reference(path.stem) == expected, path
    probe = mvm_llm_bot.scenario_reference("mvm-wall-probe-v1")
    assert GOAL in probe and "The surviving lord wins" not in probe
    config = json.loads((SCENARIOS / "mvm-wall-probe-v1.json").read_text())
    standard = json.loads((SCENARIOS / "mvm-ltn-std-v1.json").read_text())
    standard["tick_budget"] = 4800
    standard["mvm"]["probe_goal"] = GOAL
    assert config == standard

    def load(name, count):
        rows = mvm_league.load_schedule(str(SCHEDULES / name))
        assert len(rows) == count
        assert len({r["match_id"] for r in rows}) == count
        return rows

    hybrid = load("r6-hybrid.json", 18)
    expected = {(seed, a, b) for seed in range(1, 4) for opp in ("rush", "assault", "castle2")
                for a, b in (("castle_assault", opp), (opp, "castle_assault"))}
    assert {(r["seed"], r["p1"], r["p2"]) for r in hybrid} == expected
    for r in hybrid:
        opp = r["p2"] if r["p1"] == "castle_assault" else r["p1"]
        assert r["unit_id"] == f'r6-hybrid-s{r["seed"]}-castle_assault-{opp}'
        assert r["match_id"] == f'r6-hybrid-s{r["seed"]}-{r["p1"]}-vs-{r["p2"]}-p1'
        assert r["scenario"] == "mvm-ltn-std-v1"
    assert set(Counter(r["unit_id"] for r in hybrid).values()) == {2}
    smoke = load("r6-hybrid-smoke.json", 1)[0]
    assert (smoke["seed"], smoke["scenario"], smoke["p1"], smoke["p2"]) == (4, "mvm-ltn-std-v1", "castle_assault", "rush")
    models = ("llm:codex/gpt-6.1-sol", "llm:codex/gpt-6-luna", "llm:codex/gpt-6.1-terra")
    probes = load("r6-probe.json", 9)
    assert {(r["seed"], r["p1"], r["p2"]) for r in probes} == {
        (seed, model if seed != 2 else "nop", "nop" if seed != 2 else model)
        for model in models for seed in range(1, 4)}
    assert all(r["scenario"] == "mvm-wall-probe-v1" and r["unit_id"] == r["match_id"] for r in probes)
    assert len({r["unit_id"] for r in probes}) == 9
    smoke = load("r6-probe-smoke.json", 1)[0]
    assert (smoke["seed"], smoke["scenario"], smoke["p1"], smoke["p2"]) == (4, "mvm-wall-probe-v1", models[0], "nop")
    assert smoke["unit_id"] == smoke["match_id"]
    print("mvm_r6_check PASS")


if __name__ == "__main__":
    check()
