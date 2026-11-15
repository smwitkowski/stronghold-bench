"""Offline, synthetic checks for the predeclared R2 analysis."""
import json
import math
import random
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import mvm_r2_analysis as analysis

ROOT = Path(__file__).resolve().parents[1]
HAIKU = "llm:anthropic/claude-haiku-5.5"
LUNA = "llm:openai/gpt-6-luna"


def game(seed, haiku_first, winner, reason="lord dead"):
    first = "haiku" if haiku_first else "luna"
    return {"match_id": f"r2-h2h-s{seed}-{first}-p1", "unit_id": f"r2-h2h-s{seed}",
            "seed": seed, "scenario": "mvm-ltn-v4",
            "p1": HAIKU if haiku_first else LUNA, "p2": LUNA if haiku_first else HAIKU,
            "winner": winner, "reason": reason, "ticks": 100, "slices": 1,
            "model_settings": {}, "orders": {}}


def anchor_game(model, anchor, seed, model_first, winner, reason="lord dead"):
    policy = HAIKU if model == "haiku" else LUNA
    unit = f"r2-{model}-vs-{anchor}-s{seed}"
    # The ID is checked against the independently inspected schedule below.
    match = next(row for row in analysis.generate_schedules()[1]
                 if row["unit_id"] == unit and (row["p1"] == policy) == model_first)
    return dict(match, winner=winner, reason=reason, ticks=100, slices=1,
                model_settings={}, orders={})


def main():
    checked = subprocess.run([sys.executable, str(ROOT / "tools/mvm_r2_analysis.py"),
                              "schedules", "--check"], cwd=ROOT, text=True,
                             capture_output=True, check=True)
    assert "SCHEDULES OK h2h=40 units=20 anchors=36" in checked.stdout
    h2h_schedule, anchor_schedule = analysis.generate_schedules()
    assert len(h2h_schedule) == 40 and len(anchor_schedule) == 36
    assert [(r["seed"], r["p1"], r["p2"]) for r in h2h_schedule] == [
        (s, a, b) for s in range(1, 21) for a, b in ((HAIKU, LUNA), (LUNA, HAIKU))]
    assert [(r["seed"], r["p1"], r["p2"]) for r in anchor_schedule] == [
        (s, a, b) for s in range(1, 4) for model in (HAIKU, LUNA)
        for anchor in ("rush", "castle2", "assault")
        for a, b in ((model, anchor), (anchor, model))]

    # Fifteen positive and one negative nonzero pair: exact 2*(1+16)/2**16.
    # One draw and one decisive game per pair gives pair scores +/-1.
    decisive = []
    for seed in range(1, 17):
        decisive += [game(seed, True, 2 if seed <= 15 else 1),
                     game(seed, False, None, "tick cap")]
    choice_counts = []
    class CountingRandom(random.Random):
        def __init__(self, seed):
            super().__init__(seed)
            self.choices = 0
            choice_counts.append(self)

        def choice(self, sequence):
            self.choices += 1
            return super().choice(sequence)

    with patch("random.Random", CountingRandom):
        result = analysis.analyze(decisive, [])
    # Sixteen choices per resample: the declared 10,000 pair resamples.
    assert any(r.choices == 160000 for r in choice_counts)
    primary = result["primary"]
    assert (primary["pairs"], primary["nonzero_pairs"], primary["luna_positive"],
            primary["haiku_positive"]) == (16, 16, 15, 1)
    assert math.isclose(primary["p_value"], 34 / 65536, abs_tol=1e-15)
    assert primary["mean"] == 14 / 16
    # Independent percentile-bootstrap reference, including interpolated quantiles.
    rng = random.Random(1)
    means = sorted(sum(rng.choice([1] * 15 + [-1]) for _ in range(16)) / 16
                   for _ in range(10000))
    def percentile(fraction):
        pos = (len(means) - 1) * fraction
        lo = int(pos)
        return means[lo] + (means[min(lo + 1, len(means) - 1)] - means[lo]) * (pos - lo)
    assert list(primary["interval"]) == [percentile(.025), percentile(.975)]
    assert "luna" in primary["conclusion"].lower()
    assert "not separated" not in primary["conclusion"].lower()

    # All 40 games drawn, including both-lords-dead as well as cap draws.
    draws = [game(seed, first, None, "both lords dead" if seed == 1 and first else "tick cap")
             for seed in range(1, 21) for first in (True, False)]
    result_draw = analysis.analyze(draws, [])
    p = result_draw["primary"]
    assert (p["pairs"], p["nonzero_pairs"], p["p_value"], p["mean"]) == (20, 0, None, 0)
    assert list(p["interval"]) == [0, 0]
    assert "not separated at this sample size" in p["conclusion"]

    # Missing and error games do not enter the primary test. The successful
    # singleton still enters the secondary analysis. Retry succeeds once.
    error = dict(game(3, False, 1)); error.pop("winner"); error["error"] = "synthetic failure"
    retry = dict(game(4, True, 1)); retry.pop("winner"); retry["error"] = "synthetic retry"
    mixed = [game(1, True, 2), game(1, False, 2),
             game(2, True, None, "both lords dead"),
             game(3, True, 1), error, retry, game(4, True, 1),
             game(4, False, None, "tick cap")]
    anchors = [anchor_game("haiku", "castle2", 1, True, 1),
               anchor_game("luna", "castle2", 1, False, 1),
               anchor_game("luna", "rush", 1, True, None, "tick cap")]
    result_mixed = analysis.analyze(mixed, anchors)
    def r2b(row):
        return dict(row, match_id="r2b-" + row["match_id"][3:],
                    unit_id="r2b-" + row["unit_id"][3:])
    result_r2b = analysis.analyze([r2b(row) for row in mixed], [r2b(row) for row in anchors])
    assert json.loads(json.dumps(result_r2b).replace("r2b-", "r2-")) == result_mixed
    assert analysis.markdown(result_r2b) == analysis.markdown(result_mixed)
    for h2h, anchor_rows in (([r2b(mixed[0]), mixed[1]], []),
                             ([r2b(mixed[0])], [anchors[0]])):
        try:
            analysis.analyze(h2h, anchor_rows)
        except ValueError:
            pass
        else:
            raise AssertionError("mixed run prefixes accepted")
    p = result_mixed["primary"]
    assert (p["pairs"], p["nonzero_pairs"], p["luna_positive"], p["haiku_positive"]) == (2, 1, 0, 1)
    assert p["mean"] == -0.5 and p["p_value"] == 1
    assert [r["seed"] for r in result_mixed["pairs"] if not r["complete"]] == list(range(2, 4)) + list(range(5, 21))
    assert result_mixed["outcomes"] == {
        "games": 9, "draws": 3, "draw_rate": 1 / 3,
        "lord_losses": {"haiku": 2, "luna": 5},
        "lord_kills": {"haiku": 5, "luna": 2},
        "lord_death_events": {"lord dead": 6, "both lords dead": 1}, "tick_cap": 2,
        "errors": 2, "h2h_errors": 2, "anchor_errors": 0}
    assert result_mixed["seat_effect"] == {
        "all": {"seat1_wins": 4, "seat2_wins": 2, "draws": 3, "p_value": 0.6875},
        "h2h": {"seat1_wins": 2, "seat2_wins": 2, "draws": 2, "p_value": 1.0}}
    players = result_mixed["ratings"]["players"]
    assert players[HAIKU]["games"] == 7 and players[LUNA]["games"] == 8
    assert players["castle2"]["rating"] == 1000
    assert result_mixed["anchor_results"]["haiku"]["castle2"] == {"wins": 1, "draws": 0, "losses": 0}
    assert result_mixed["anchor_results"]["luna"]["castle2"] == {"wins": 0, "draws": 0, "losses": 1}
    # Schedule identity must not be silently trusted from result files.
    bad = dict(game(1, True, 1), scenario="wrong-scenario")
    try:
        analysis.analyze([bad], [])
    except ValueError:
        pass
    else:
        raise AssertionError("mismatched scenario accepted")

    # A tick-cap result may be decisive. Both seat orders count as wins,
    # and neither outcome implies a lord death.
    cap_wins = [game(1, True, 1, "tick cap"), game(1, False, 2, "tick cap")]
    cap_result = analysis.analyze(cap_wins, [])
    assert cap_result["primary"]["mean"] == -2
    assert cap_result["primary"]["haiku_positive"] == 1
    assert cap_result["outcomes"]["tick_cap"] == 2
    assert cap_result["outcomes"]["draws"] == 0
    assert cap_result["outcomes"]["lord_kills"] == {"haiku": 0, "luna": 0}
    assert cap_result["seat_effect"]["h2h"] == {
        "seat1_wins": 1, "seat2_wins": 1, "draws": 0, "p_value": 1.0}

    # Command output, JSON serialization, and determinism are checked end-to-end.
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        h, a, output = directory / "h.jsonl", directory / "a.jsonl", directory / "out.json"
        h.write_text("".join(json.dumps(row) + "\n" for row in draws))
        a.write_text("")
        command = [sys.executable, str(ROOT / "tools/mvm_r2_analysis.py"), "report",
                   "--h2h", str(h), "--anchors", str(a), "--json", str(output)]
        first = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=True)
        parsed = json.loads(output.read_text())
        second = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=True)
        assert first.stdout == second.stdout and parsed == json.loads(output.read_text())
        assert "not separated at this sample size" in first.stdout
        assert parsed["primary"] == result_draw["primary"]
        h.write_text("".join(json.dumps(r2b(row)) + "\n" for row in draws))
        r2b_report = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=True)
        assert r2b_report.stdout == first.stdout
        rows_command = [sys.executable, str(ROOT / "tools/mvm_r2_analysis.py"), "rows", str(h)]
        rows_result = subprocess.run(rows_command, cwd=ROOT, text=True, capture_output=True, check=True)
        assert "finished rows: 40" in rows_result.stdout and "draws: 40" in rows_result.stdout
    print("MVM-R2-ANALYSIS PASS")


if __name__ == "__main__":
    main()
