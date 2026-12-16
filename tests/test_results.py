import json

import pytest

from eval import results as res


def run(i, p1, p2, *, status="finished", winner=1, reason="lord dead", unit="u1", seed=1, track="arena", tiebreak=None,
        cohort="c", scenario="pvp-ltn-lord-death", cost=1.0, valid=True):
    return {"id": f"run-{i:03d}", "cohort": cohort, "track": track, "in_results": True, "match_id": f"m{i}",
            "players": {"p1": p1, "p2": p2}, "scenario": scenario, "seed": seed, "unit_id": unit, "status": status,
            "winner": winner if status == "finished" else None, "reason": reason if status == "finished" else None,
            "tiebreak": tiebreak, "slices": 10, "requests": 5, "cost": {"actual_cost": cost, "source": res.COST_BASIS_LABELS[0]},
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
    out = res.build({"runs": []}, pilot, {"ratings": {A: 1200}, "source": res.ELO_TEXT_LABELS[1]})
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


@pytest.mark.parametrize("leak", ["email", "hex-method", "opt-path-cost", "transcript-key"])
def test_private_values_fail_closed_and_neither_file_is_written(tmp_path, leak):
    """Astra's synthetic leaks: each one stops the build before results.json or summary.md exists."""
    first, second = run(1, A, B, unit="ab"), run(2, B, A, unit="ab", winner=2)
    if leak == "email":
        first["reason"] = "lord dead, report to someone@example.com"
    elif leak == "hex-method":
        first["verification"]["method"] = "checked with " + "ab" * 32
    elif leak == "opt-path-cost":
        first["cost"]["source"] = "estimate from /opt/bench/prices.json"
    pilot = {"suite": "s", "matches": [], "usage": {"requests": 3}}
    if leak == "transcript-key":
        pilot["usage"]["raw_transcript"] = "USER: my secret plan"
    (tmp_path / "m.json").write_text(json.dumps({"runs": [first, second]}))
    (tmp_path / "pilot.json").write_text(json.dumps(pilot))
    argv = [str(tmp_path / "m.json"), "-o", str(tmp_path / "out"), "--resamples", "1000", "--pilot", str(tmp_path / "pilot.json")]
    with pytest.raises(ValueError):
        res.main(argv)
    assert not (tmp_path / "out" / "results.json").exists() and not (tmp_path / "out" / "summary.md").exists()


def test_text_and_schema_checks():
    for bad in ("a@b.co", "x " + "0" * 40, "see /opt/x/y", "/root/m.jsonl", "~/notes", "C:\\Users\\me", "../up", "a\x00b"):
        with pytest.raises(ValueError):
            res.check_text(bad)
    for ok in ("llm:openai/gpt-6.1-terra", "practicemodelabs.com /stronghold-bench/ leaderboard", "max(a, b), $8.27"):
        res.check_text(ok)
    good = res.build({"runs": [run(1, A, B, unit="ab"), run(2, B, A, unit="ab", winner=2)]}, resamples=1000)
    res.sanitize_check(good)
    edits = [lambda r: r["arena"][0]["games_list"][0].update(log_sha256="x"),        # not a digest
             lambda r: r["arena"][0]["games_list"][0].update(cost="a" * 64),         # a string where a number belongs
             lambda r: r["arena"][0]["players"].update({"bad label!": {}}),          # not a label
             lambda r: r["arena"][0].update(Mac=1),                                  # unknown field
             lambda r: r["arena"][0]["games_list"][0].update(slices=[{"log_sha256": "ab" * 32}]),  # nested where a scalar belongs
             lambda r: r["arena"][0]["efficiency"].update(cost_basis=["USER: hello"])]  # not an approved label
    for edit in edits:
        bad = json.loads(json.dumps(good))
        edit(bad)
        with pytest.raises(ValueError):
            res.sanitize_check(bad)


@pytest.mark.parametrize("probe", ["nested-suite", "hex-under-slices", "free-text-cost", "observer-player"])
def test_astras_second_probes_fail_closed(tmp_path, probe):
    """Each probe once wrote both files; now the build stops and neither file exists."""
    first, second = run(175, A, B, unit="ab"), run(176, B, A, unit="ab", winner=2)
    pilot = {"suite": "s", "matches": [{"match_id": "x", "p1": A, "p2": B, "status": "finished", "winner": 1}]}
    if probe == "nested-suite":
        pilot["suite"] = [[{"source": "USER: synthetic conversation"}]]
    elif probe == "hex-under-slices":
        first["slices"] = [{"log_sha256": "ab" * 32}]
    elif probe == "free-text-cost":
        first["cost"]["source"] = "USER: synthetic conversation"
    elif probe == "observer-player":
        first["players"]["observer"] = "internal.example.test"
    (tmp_path / "m.json").write_text(json.dumps({"runs": [first, second]}))
    (tmp_path / "pilot.json").write_text(json.dumps(pilot))
    with pytest.raises(ValueError):
        res.main([str(tmp_path / "m.json"), "-o", str(tmp_path / "out"), "--resamples", "1000", "--pilot", str(tmp_path / "pilot.json")])
    assert not (tmp_path / "out" / "results.json").exists() and not (tmp_path / "out" / "summary.md").exists()


def test_duplicate_match_ids_are_rejected_before_counting():
    """run-175/176 given one match ID: ratings would keep only the last row, so one rated pair would fit one game."""
    first, second = run(175, A, B, unit="ab"), run(176, B, A, unit="ab", winner=2)
    second["match_id"] = first["match_id"]
    with pytest.raises(ValueError, match="duplicate match IDs"):
        res.build({"runs": [first, second]}, resamples=1000)


def test_every_rated_pair_fits_two_games(monkeypatch):
    real = res.rate
    monkeypatch.setattr(res, "rate", lambda rows, **kw: real(rows[:1], **kw))  # as if a leg were dropped in the fit
    with pytest.raises(ValueError, match="fitted games"):
        res.build({"runs": [run(1, A, B, unit="ab"), run(2, B, A, unit="ab", winner=2)]}, resamples=1000)


def test_legacy_elo_rejects_a_player_not_seated_in_the_pilot(tmp_path):
    """Astra r3: a valid-looking label outside every pilot seat stops the build; neither file is written."""
    first, second = run(1, A, B, unit="ab"), run(2, B, A, unit="ab", winner=2)
    pilot = {"suite": "s", "matches": [{"match_id": "x", "p1": A, "p2": B, "status": "finished", "winner": 1}]}
    elo = {"ratings": {A: 1200, B: 1000, "internal.example.test": 1234}, "source": res.ELO_TEXT_LABELS[1]}
    for name, obj in (("m.json", {"runs": [first, second]}), ("pilot.json", pilot), ("elo.json", elo)):
        (tmp_path / name).write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="not seated"):
        res.main([str(tmp_path / "m.json"), "-o", str(tmp_path / "out"), "--resamples", "1000",
                  "--pilot", str(tmp_path / "pilot.json"), "--legacy-elo", str(tmp_path / "elo.json")])
    assert not (tmp_path / "out" / "results.json").exists() and not (tmp_path / "out" / "summary.md").exists()
    del elo["ratings"]["internal.example.test"]
    assert set(res.build({"runs": []}, pilot, elo)["legacy_pilot"]["original_elo"]["ratings"]) == {A, B}
