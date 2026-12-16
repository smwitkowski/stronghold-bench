"""eval.skills challenge schema, registry and objective predicates (offline fixtures, no engine)."""
import copy
import json

import pytest

import eval.skills as skills
from eval.skills import SpecError, evaluate, load, metric, scored_state, validate

SPECS = load()


def test_registry_holds_24_challenges_three_per_category():
    assert len(SPECS) == 24
    for category in skills.CATEGORIES:
        assert sum(s["category"] == category for s in SPECS.values()) == 3, category


def test_every_spec_commits_to_one_heldout_file():
    assert len({s["variants"]["heldout_commitment"] for s in SPECS.values()}) == 1


@pytest.mark.parametrize("cid", sorted(SPECS))
def test_objective_passes_positive_and_fails_negative_example(cid):
    spec = SPECS[cid]
    good = evaluate(spec["objective"], spec["examples"]["positive"])
    bad = evaluate(spec["objective"], spec["examples"]["negative"])
    assert good["pass"] is True and bad["pass"] is False
    for result in (good, bad):
        assert 0.0 <= result["score"] <= 1.0
    assert good["score"] > bad["score"]
    assert skills.fixture_ok(spec) and skills.status(spec) in ("fixture-ok", "live-validated", "draft")


@pytest.mark.parametrize("cid", sorted(SPECS))
def test_challenge_scenario_is_deterministic_and_ends_at_end_tick(cid):
    spec = SPECS[cid]
    var = skills.variant(spec)
    raw = skills.scenario_bytes(spec, var)
    assert raw == skills.scenario_bytes(spec, var)
    scenario = json.loads(raw)
    assert scenario["tick_budget"] == spec["end_tick"] and scenario["cap_rule"] == "lord_health"
    assert (scenario.get("ai_seat") == 2) == (spec["stressor"] == "cpu")
    for v in spec["variants"]["public"]:
        assert json.loads(skills.scenario_bytes(spec, skills.variant(spec, v["id"])))["tick_budget"] == spec["end_tick"]


def some_spec():
    return copy.deepcopy(next(iter(SPECS.values())))


@pytest.mark.parametrize("path", [(), ("scenario",), ("objective",), ("objective", "pass"), ("objective", "score"),
                                  ("examples",), ("examples", "positive"), ("examples", "positive", "summary", "1"),
                                  ("variants",), ("policies",)])
def test_schema_rejects_unknown_fields(path):
    spec = some_spec()
    node = spec
    for key in path:
        node = node[key]
    node["surprise"] = 1
    with pytest.raises(SpecError, match="unknown fields"):
        validate(spec)


@pytest.mark.parametrize("change, message", [
    (lambda s: s.update(id="xx-1"), "prefix"),
    (lambda s: s.update(category="vibes"), "category"),
    (lambda s: s["objective"].update(metric="agent.gold_per_peasant"), "unknown metric"),
    (lambda s: s["objective"].update(metric={"pow": ["agent.gold", 2]}), "unknown operation"),
    (lambda s: s["objective"].update(metric={"diff": ["agent.gold"]}), "two arguments"),
    (lambda s: s["objective"]["score"].update(full=s["objective"]["score"]["zero"]), "different"),
    (lambda s: s["objective"]["pass"].update(op="~"), "op"),
    (lambda s: s["scenario"].update(base="pvp-ltn-lord-death"), "lord_death"),
    (lambda s: s["scenario"].update(base="../secret"), "name"),
    (lambda s: s.update(stressor="cpu") if s["stressor"] != "cpu" else s.update(stressor="none"), "stressor"),
    (lambda s: s.update(stressor="bot:nonesuch"), "stressor"),
    (lambda s: s.update(handoff_tick=s["end_tick"]), "handoff_tick"),
    (lambda s: s["variants"].update(heldout_commitment="abc"), "SHA-256"),
    (lambda s: s["variants"]["public"].append({"id": "public", "seed": 2}), "id"),
    (lambda s: s["examples"]["positive"]["summary"]["1"].pop("gold"), "missing"),
    (lambda s: s["policies"].update(positive="nonesuch"), "policy"),
    (lambda s: (s.update(status="draft"), s.pop("status_reason", None)), "status_reason"),
])
def test_schema_rejects_malformed_specs(change, message):
    spec = some_spec()
    change(spec)
    with pytest.raises(SpecError, match=message):
        validate(spec)


def state(**agent):
    summary = {f: 0 for f in skills.SUMMARY_FIELDS}
    summary.update(enclosed=False, was_enclosed=False)
    return {"tick": 6000, "outcome": {"winner": None, "reason": "lord health"},
            "summary": {"1": dict(summary, **agent), "2": dict(summary, gold=100, lord_hp=50, lord_max_hp=200)}}


def test_metric_arithmetic():
    s = state(gold=300, lord_hp=150, lord_max_hp=200, enclosed=True)
    assert metric("agent.enclosed", s) == 1 and metric("opponent.gold", s) == 100
    assert metric({"sum": ["agent.gold", "opponent.gold", 5]}, s) == 405
    assert metric({"diff": ["agent.gold", "opponent.gold"]}, s) == 200
    assert metric({"ratio": ["agent.lord_hp", "agent.lord_max_hp"]}, s) == 0.75
    assert metric({"ratio": ["agent.gold", "agent.tax_net"]}, s) == 0
    assert metric({"min": ["agent.gold", {"ratio": ["opponent.lord_hp", "opponent.lord_max_hp"]}]}, s) == 0.25
    assert metric("match.end_tick", s) == 6000 and metric("match.agent_won", s) == 0


def test_score_is_linear_clamped_and_gated():
    objective = {"metric": "agent.gold", "pass": {"op": ">=", "value": 200}, "score": {"zero": 100, "full": 300},
                 "require": [{"metric": "agent.popularity", "op": ">=", "value": 50}]}
    assert evaluate(objective, state(gold=250, popularity=60)) == {
        "value": 250, "pass": True, "score": 0.75, "gates": [{"metric": "agent.popularity", "value": 60, "ok": True}]}
    assert evaluate(objective, state(gold=900, popularity=60))["score"] == 1.0
    assert evaluate(objective, state(gold=50, popularity=60))["score"] == 0.0
    gated = evaluate(objective, state(gold=900, popularity=40))
    assert (gated["pass"], gated["score"]) == (False, 0.0)
    falling = dict(objective, score={"zero": 300, "full": 100})  # lower is better
    assert evaluate(falling, state(gold=150, popularity=60))["score"] == 0.75
    assert evaluate(objective, None) == {"value": None, "pass": False, "score": 0.0, "gates": []}


def test_scored_state_reads_only_a_signed_match_end_summary():
    end = {"kind": "match_end", "tick": 6000, "outcome": {"winner": 1, "reason": "lord dead"},
           "summary": state()["summary"]}
    assert scored_state([{"kind": "start"}, end]) == {"tick": 6000, "outcome": end["outcome"], "summary": end["summary"]}
    assert scored_state([{"kind": "start"}]) is None
    assert scored_state([dict(end, outcome={"error": "boom"})]) is None
    assert scored_state([dict(end, summary={"1": {}})]) is None


def test_list_command_shows_every_challenge(capsys):
    from eval.skills.__main__ import main
    assert main(["list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 24 and all(line.split()[1] in ("defined", "fixture-ok", "live-validated", "draft") for line in lines)


def test_the_challenges_readme_lists_every_challenge_with_its_status():
    from pathlib import Path
    text = (Path(skills.__file__).parent / "challenges" / "README.md").read_text()
    for spec in load().values():
        assert f"| {spec['id']} | {spec['category']} |" in text and f"| {spec['status']} |" in text
