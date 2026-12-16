import json

import pytest

from eval import results as res


def run(i, p1, p2, *, status="finished", winner=1, reason="lord dead", unit="u1", seed=1, track="arena", tiebreak=None,
        cohort="c", scenario="pvp-ltn-lord-death", cost=1.0, valid=True):
    return {"id": f"run-{i:03d}", "cohort": cohort, "track": track, "in_results": True, "match_id": f"m{i}",
            "players": {"p1": p1, "p2": p2}, "scenario": scenario, "seed": seed, "unit_id": unit, "status": status,
            "winner": winner if status == "finished" else None, "reason": reason if status == "finished" else None,
            "tiebreak": tiebreak, "slices": 10, "requests": 5, "cost": {"actual_cost": cost, "source": "test"},
            "verification": {"valid": valid}, "log": {"sha256": "0" * 64}}


A, B, C = "llm:a/x", "llm:b/y", "llm:c/z"


def test_only_complete_verified_swaps_are_rated():
    runs = [run(1, A, B, unit="ab"), run(2, B, A, unit="ab", winner=2),       # complete pair: A won both
            run(3, A, C, unit="ac"),                                            # unpaired finish
            run(4, B, C, unit="bc"), run(5, C, B, unit="bc", status="timeout"),  # one leg timed out
            run(6, A, C, unit="ac2"), run(7, C, A, unit="ac2", valid=False)]     # a leg failed verification
    out = res.build({"runs": runs}, resamples=1000)
    cohort = out["arena"][0]
    assert cohort["pairs"]["rated"] == 1 and cohort["pairs"]["total"] == 4
    why = {x["unit_id"]: x["why_not_rated"] for x in cohort["pairs"]["list"]}
    assert why == {"ab": None, "ac": "no partner leg", "bc": "a leg did not finish (finished, timeout)", "ac2": "a leg's log did not verify"}
    assert [x["result"] for x in cohort["pairs"]["list"] if x["rated"]] == [f"{A} won both legs"]
    ratings = cohort["rating"]["players"]
    assert set(ratings) == {A, B} and C not in ratings  # C only has unpaired or unfinished games
    assert ratings[A]["rating"] > ratings[B]["rating"] and ratings[A]["low"] <= ratings[A]["rating"] <= ratings[A]["high"]
    assert cohort["players"][C]["rated_games"] == 0 and cohort["players"][A]["rated_games"] == 2
    assert cohort["sign_tests"] == [{"a": A, "b": B, "positive": 1, "negative": 0, "ties": 0, "p_value": 1.0}]
    assert cohort["efficiency"]["cost_total"] == 7.0 and cohort["efficiency"]["cost_per_rated_pair"] == 7.0
    assert cohort["efficiency"]["cost_per_finished_game"] == round(7.0 / 6, 4)


def test_a_timeout_is_never_a_draw():
    runs = [run(1, A, B, unit="ab", status="timeout"), run(2, B, A, unit="ab", status="timeout"),
            run(3, A, B, unit="ab2", winner=None, reason="lord health"), run(4, B, A, unit="ab2", winner=None, reason="lord health")]
    cohort = res.build({"runs": runs}, resamples=1000)["arena"][0]
    assert cohort["games"]["timeout"] == 2 and cohort["games"]["outcomes"]["draw"] == 2
    assert cohort["players"][A]["draws"] == 2 and cohort["players"][A]["timeout"] == 2
    assert [x["rated"] for x in cohort["pairs"]["list"]] == [False, True]  # only the drawn, finished pair
    assert res.outcome(runs[0]) is None and res.outcome(runs[2]) == "draw"


def test_campaign_is_per_lord_and_failures_stay_separate():
    runs = [run(1, A, "cpu", track="campaign", scenario="cpu-wolf-height", tiebreak="lord_health", reason="lord health", unit=None),
            run(2, A, "cpu", track="campaign", scenario="cpu-rat", unit=None, seed=2),
            run(3, A, "cpu", track="campaign", scenario="cpu-rat", unit=None, status="error", seed=3)]
    rows = {r["lord"]: r for r in res.build({"runs": runs}, resamples=1000)["campaign"][0]["rows"]}
    assert rows["wolf"]["wins"] == 1 and rows["wolf"]["outcomes"]["lord_health"] == 1
    assert rows["rat"]["wins"] == 1 and rows["rat"]["error"] == 1 and rows["rat"]["seeds"] == [2, 3] and rows["rat"]["started"] == 2


def test_legacy_pilot_is_shown_unchanged_and_output_is_sanitized(tmp_path):
    pilot = {"suite": "s", "matches": [{"match_id": "x", "p1": A, "p2": B, "status": "finished", "winner": 1},
                                       {"match_id": "y", "p1": B, "p2": A, "status": "unfinished", "winner": None}]}
    out = res.build({"runs": []}, pilot, {"ratings": {A: 1200}, "source": "the published page"})
    assert out["legacy_pilot"]["label"] == "legacy pilot (unpaired)"
    assert out["legacy_pilot"]["players"][A] == {"games": 2, "wins": 1, "losses": 0, "draws": 0, "unfinished": 1}
    for leak in ({"path": "x"}, {"a": "/root/crusader-bench/logs/m.jsonl"}, {"mac": "f" * 64}, {"b": ["/Users/me/x"]}):
        with pytest.raises(ValueError):
            res.sanitize_check(leak)
    (tmp_path / "m.json").write_text(json.dumps({"runs": [{**run(1, A, B, unit="ab"), "path": "/root/x"}, run(2, B, A, unit="ab", winner=2)]}))
    assert res.main([str(tmp_path / "m.json"), "-o", str(tmp_path / "out"), "--resamples", "1000"]) == 0
    text = (tmp_path / "out" / "results.json").read_text()
    assert "/root/" not in text and "llm:a/x won both legs" in text
    assert "| llm:a/x |" in (tmp_path / "out" / "summary.md").read_text()
