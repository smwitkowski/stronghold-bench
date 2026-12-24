"""Skills track: one JSON challenge spec per file, a registry loader and the objective predicate library.

A challenge is scored on the referee's signed `match_end` record only: its per-seat `summary` (bridge.referee
MatchReferee._match_summary), its `outcome` and its `tick`. Nothing else in a match is signed as state, so objectives
read only those fields and `verify` can recompute them from the log. The agent is always seat 1; the stressor is seat 2.
"""
import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCENARIO_DIR = ROOT / "bridge" / "scenarios"
CHALLENGE_DIR = Path(__file__).resolve().parent / "challenges"

CATEGORIES = ("economy", "resources", "planning", "spatial", "defense", "adaptability", "long-term", "competitive")
PREFIX = {"economy": "econ", "resources": "res", "planning": "plan", "spatial": "spat", "defense": "def",
          "adaptability": "adapt", "long-term": "lt", "competitive": "ci"}
STATUSES = ("defined", "draft", "live-validated")
# The per-seat fields of the signed match_end summary (bridge.referee MatchReferee._match_summary), exactly.
SUMMARY_FIELDS = ("lord_hp", "lord_max_hp", "army_gold", "siege_gold", "kill_points", "fort_gold", "fort_damage_taken",
                  "enclosed", "was_enclosed", "gold", "stock_sell_gold", "tax_net", "food_delivered", "population",
                  "popularity")
MATCH_FIELDS = ("end_tick", "agent_won", "opponent_won")
OPS = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, "<": lambda a, b: a < b,
       "==": lambda a, b: a == b}
ARITH = ("sum", "diff", "ratio", "min", "max")
OVERRIDES = ("start_gold", "peace_ticks")  # tick_budget is always end_tick, so the match ends (and is scored) there
SPEC_KEYS = {"id", "category", "title", "brief", "scenario", "seed", "handoff_tick", "end_tick", "stressor", "objective",
             "limits", "examples", "variants", "policies", "status", "status_reason"}
REQUIRED = SPEC_KEYS - {"handoff_tick", "status_reason"}
MAX_SEED = 2 ** 31 - 1


class SpecError(ValueError):
    pass


def _check(ok, message):
    if not ok:
        raise SpecError(message)


def _int(value, lo=0, hi=None):
    return type(value) is int and value >= lo and (hi is None or value <= hi)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _keys(obj, allowed, where, required=()):
    _check(isinstance(obj, dict), f"{where} must be an object")
    unknown = set(obj) - set(allowed)
    _check(not unknown, f"{where}: unknown fields {sorted(unknown)}")
    missing = set(required) - set(obj)
    _check(not missing, f"{where}: missing fields {sorted(missing)}")


# ---- objective predicates -------------------------------------------------------------------------------------------

def _check_metric(expr, where):
    if isinstance(expr, str):
        seat, _, field = expr.partition(".")
        _check((seat in ("agent", "opponent") and field in SUMMARY_FIELDS) or (seat == "match" and field in MATCH_FIELDS),
               f"{where}: unknown metric {expr!r}")
        return
    if _number(expr):
        return
    _check(isinstance(expr, dict) and len(expr) == 1, f"{where}: a metric is a field, a number or one operation")
    (op, args), = expr.items()
    _check(op in ARITH, f"{where}: unknown operation {op!r}")
    _check(isinstance(args, list) and (len(args) == 2 if op in ("diff", "ratio") else len(args) >= 2),
           f"{where}: {op} takes {'two' if op in ('diff', 'ratio') else 'two or more'} arguments")
    for arg in args:
        _check_metric(arg, where)


def metric(expr, state):
    """A metric's value on a scored state {"tick", "outcome", "summary"}. Booleans read as 0 or 1. ratio x/0 is 0."""
    if isinstance(expr, str):
        seat, _, field = expr.partition(".")
        if seat == "match":
            winner = (state.get("outcome") or {}).get("winner")
            return {"end_tick": state["tick"], "agent_won": int(winner == 1), "opponent_won": int(winner == 2)}[field]
        value = state["summary"]["1" if seat == "agent" else "2"][field]
        return int(value) if type(value) is bool else value
    if not isinstance(expr, dict):
        return expr
    (op, args), = expr.items()
    values = [metric(a, state) for a in args]
    if op == "sum":
        return sum(values)
    if op == "diff":
        return values[0] - values[1]
    if op == "ratio":
        return values[0] / values[1] if values[1] else 0
    return min(values) if op == "min" else max(values)


def _check_objective(obj):
    _keys(obj, {"metric", "pass", "score", "require", "note"}, "objective", {"metric", "pass", "score"})
    _check_metric(obj["metric"], "objective.metric")
    _keys(obj["pass"], {"op", "value"}, "objective.pass", {"op", "value"})
    _check(obj["pass"]["op"] in OPS and _number(obj["pass"]["value"]), "objective.pass: op and numeric value")
    _keys(obj["score"], {"zero", "full"}, "objective.score", {"zero", "full"})
    _check(_number(obj["score"]["zero"]) and _number(obj["score"]["full"]) and obj["score"]["zero"] != obj["score"]["full"],
           "objective.score: zero and full must be different numbers")
    _check(isinstance(obj.get("require", []), list), "objective.require must be a list")
    for i, gate in enumerate(obj.get("require", [])):
        _keys(gate, {"metric", "op", "value"}, f"objective.require[{i}]", {"metric", "op", "value"})
        _check_metric(gate["metric"], f"objective.require[{i}]")
        _check(gate["op"] in OPS and _number(gate["value"]), f"objective.require[{i}]: op and numeric value")
    _check(isinstance(obj.get("note", ""), str), "objective.note must be text")


def evaluate(objective, state):
    """{"value", "pass", "score", "gates"}: score is the metric mapped linearly from score.zero (0) to score.full (1) and
    clamped to [0, 1]; a failed require gate makes pass false and score 0. state None (no signed summary) fails."""
    if state is None:
        return {"value": None, "pass": False, "score": 0.0, "gates": []}
    value = metric(objective["metric"], state)
    gates = [{"metric": g["metric"], "value": metric(g["metric"], state), "ok": OPS[g["op"]](metric(g["metric"], state), g["value"])}
             for g in objective.get("require", [])]
    gated = all(g["ok"] for g in gates)
    zero, full = objective["score"]["zero"], objective["score"]["full"]
    score = min(1.0, max(0.0, (value - zero) / (full - zero))) if gated else 0.0
    passed = gated and OPS[objective["pass"]["op"]](value, objective["pass"]["value"])
    return {"value": value, "pass": bool(passed), "score": round(float(score), 6), "gates": gates}


def scored_state(entries):
    """The scored state from a signed episode's rows: the match_end record's tick, outcome and summary. None if the
    match has no match_end with a two-seat summary (unfinished, or a referee error)."""
    end = next((e for e in reversed(entries) if e.get("kind") == "match_end"), None)
    if not end or not isinstance(end.get("summary"), dict) or set(end["summary"]) != {"1", "2"}:
        return None
    if not isinstance(end.get("outcome"), dict) or "error" in end["outcome"]:
        return None
    return {"tick": end["tick"], "outcome": end["outcome"], "summary": end["summary"]}


def _check_state(state, where):
    _keys(state, {"tick", "outcome", "summary", "source"}, where, {"tick", "outcome", "summary"})
    _check(_int(state["tick"]), f"{where}.tick")
    _check(isinstance(state["outcome"], dict) and state["outcome"].get("winner") in (None, 1, 2), f"{where}.outcome")
    _keys(state["summary"], {"1", "2"}, f"{where}.summary", {"1", "2"})
    for seat in ("1", "2"):
        _keys(state["summary"][seat], SUMMARY_FIELDS, f"{where}.summary.{seat}", SUMMARY_FIELDS)
        for field in SUMMARY_FIELDS:
            v = state["summary"][seat][field]
            _check(type(v) is bool if field in ("enclosed", "was_enclosed") else _number(v), f"{where}.summary.{seat}.{field}")


# ---- scenarios and variants -----------------------------------------------------------------------------------------

def base_scenario(name):
    _check(isinstance(name, str) and re.fullmatch(r"[a-z0-9-]+", name or "") is not None, "scenario.base must be a name")
    path = SCENARIO_DIR / f"{name}.json"
    _check(path.is_file(), f"unknown base scenario {name!r}")
    return json.loads(path.read_text())


def scenario_name(spec, variant_id):
    return f"skills-{spec['id']}-{variant_id}"


def _check_scenario(spec):
    cid = spec["id"]
    base = base_scenario(spec["scenario"]["base"])
    _check(base.get("cap_rule") != "lord_death", f"{cid}: a lord_death scenario never ends at end_tick")
    slice_ticks = base.get("slice_ticks", 200)
    _check(_int(spec["end_tick"], slice_ticks, 40000), f"{cid}: end_tick")
    stressor = spec["stressor"]
    _check(stressor in ("none", "cpu") or (isinstance(stressor, str) and stressor.startswith("bot:")), f"{cid}: stressor")
    _check((stressor == "cpu") == (base.get("ai_seat") == 2), f"{cid}: stressor cpu needs a CPU scenario and only that")
    if stressor.startswith("bot:"):
        from .policies import POLICIES
        _check(stressor[4:] in POLICIES, f"{cid}: unknown stressor bot {stressor[4:]!r}")
        _check(stressor != "bot:nop", f"{cid}: bot:nop never sends an order, which fails every run; use 'none'")


def effective_spec(spec, var):
    """Apply only the permitted variant fields, preserving the public spec."""
    scenario = {**spec["scenario"], **{k: var[k] for k in ("base", *OVERRIDES) if k in var}}
    return {**spec, "scenario": scenario, **{k: var[k] for k in ("brief", "objective", "stressor") if k in var}}


def commitments(spec):
    variants = spec["variants"]
    return (variants["heldout_commitment"], *variants.get("previous_commitments", []))


def variant(spec, variant_id="public", heldout=None):
    """Resolve overrides for the public default, a listed public variant, or a held-out one
    (heldout: the parsed private file)."""
    if variant_id == "public":
        return {"id": "public", "seed": spec["seed"]}
    if heldout is not None:
        private = heldout.get("challenges", {}).get(spec["id"], [])
        ids = [v.get("id") for v in private]
        _check(len(ids) == len(set(ids)) and not {"public", *(v["id"] for v in spec["variants"]["public"])} & set(ids),
               f"heldout {spec['id']}: ids must differ from each other and from the public ones")
        for v in private:
            if v["id"] == variant_id:
                _check_variant(spec, v, f"heldout {spec['id']}")
                return dict(v)
    for v in spec["variants"]["public"]:
        if v["id"] == variant_id:
            return dict(v)
    raise SpecError(f"{spec['id']}: unknown variant {variant_id!r}")


def scenario_bytes(spec, var):
    """The effective scenario file for a run: the base scenario, the spec's and the variant's overrides, and
    tick_budget = end_tick. Deterministic, so verify recomputes its SHA-256 (the start record's scenario_sha256)."""
    spec = effective_spec(spec, var)
    scenario = base_scenario(spec["scenario"]["base"])
    scenario.update({k: v for k, v in spec["scenario"].items() if k != "base"})
    scenario["tick_budget"] = spec["end_tick"]
    return (json.dumps(scenario, indent=2, sort_keys=True) + "\n").encode()


def _check_variant(spec, v, where):
    _keys(v, {"id", "seed", "base", "stressor", "brief", "objective", *OVERRIDES}, where, {"id", "seed"})
    _check(isinstance(v["id"], str) and re.fullmatch(r"[a-z0-9]+", v["id"]) is not None and v["id"] != "public",
           f"{where}: id must be lowercase letters and digits, not 'public'")
    _check(_int(v["seed"], 1, MAX_SEED), f"{where}: seed")
    _check(_int(v.get("start_gold", 0), 0, 100000) and _int(v.get("peace_ticks", 0), 0), f"{where}: overrides")
    _check_scenario(effective_spec(spec, v))
    if "brief" in v:
        _check(isinstance(v["brief"], str) and v["brief"].strip(), f"{where}: brief must be text")
    if "objective" in v:
        _check(v.get("base", spec["scenario"]["base"]) != spec["scenario"]["base"], f"{where}: objective needs a different base")
        _check_objective(v["objective"])


def heldout_commitment(data: bytes):
    return hashlib.sha256(data).hexdigest()


# ---- spec validation and registry -----------------------------------------------------------------------------------

def validate(spec, filename=None):
    """Raise SpecError unless spec is a well-formed challenge. Unknown fields are refused at every level."""
    _keys(spec, SPEC_KEYS, "challenge", REQUIRED)
    cid = spec["id"]
    _check(spec["category"] in CATEGORIES, f"{cid}: unknown category")
    _check(isinstance(cid, str) and re.fullmatch(rf"{PREFIX[spec['category']]}-[0-9]+", cid) is not None,
           f"id must be the category prefix plus a number: {cid!r}")
    _check(filename is None or filename == f"{cid}.json", f"{cid}: file name must be {cid}.json")
    for field in ("title", "brief"):
        _check(isinstance(spec[field], str) and spec[field].strip(), f"{cid}: {field} must be text")
    _check(isinstance(spec["limits"], list) and spec["limits"] and all(isinstance(x, str) and x for x in spec["limits"]),
           f"{cid}: limits must be a non-empty list of text")
    _keys(spec["scenario"], {"base", *OVERRIDES}, f"{cid}.scenario", {"base"})
    _check_scenario(spec)
    _check(_int(spec["scenario"].get("start_gold", 0), 0, 100000) and _int(spec["scenario"].get("peace_ticks", 0), 0),
           f"{cid}: scenario overrides")
    _check(_int(spec["seed"], 1, MAX_SEED), f"{cid}: seed")
    if spec.get("handoff_tick") is not None:
        _check(_int(spec["handoff_tick"], 1) and spec["handoff_tick"] < spec["end_tick"], f"{cid}: handoff_tick")
    _check_objective(spec["objective"])
    _keys(spec["examples"], {"positive", "negative"}, f"{cid}.examples", {"positive", "negative"})
    for kind in ("positive", "negative"):
        _check_state(spec["examples"][kind], f"{cid}.examples.{kind}")
    _keys(spec["variants"], {"public", "heldout_commitment", "previous_commitments"}, f"{cid}.variants", {"public", "heldout_commitment"})
    _check(isinstance(spec["variants"]["public"], list), f"{cid}.variants.public must be a list")
    ids = set()
    for i, v in enumerate(spec["variants"]["public"]):
        _check_variant(spec, v, f"{cid}.variants.public[{i}]")
        _check(v["id"] not in ids, f"{cid}: duplicate variant {v['id']}")
        ids.add(v["id"])
    _check(isinstance(spec["variants"].get("previous_commitments", []), list), f"{cid}: previous_commitments must be a list")
    for digest in commitments(spec):
        _check(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest),
               f"{cid}: heldout_commitment must be a SHA-256 hex digest")
    _keys(spec["policies"], {"positive", "negative"}, f"{cid}.policies", {"positive", "negative"})
    from .policies import POLICIES
    for kind in ("positive", "negative"):
        _check(spec["policies"][kind] in POLICIES, f"{cid}: unknown {kind} policy {spec['policies'][kind]!r}")
    _check(spec["status"] in STATUSES, f"{cid}: status")
    _check(spec["status"] != "draft" or isinstance(spec.get("status_reason"), str) and spec["status_reason"],
           f"{cid}: a draft needs a status_reason")
    return spec


def fixture_ok(spec):
    """The objective passes its positive example and fails its negative one."""
    return evaluate(spec["objective"], spec["examples"]["positive"])["pass"] and \
        not evaluate(spec["objective"], spec["examples"]["negative"])["pass"]


def load(directory=CHALLENGE_DIR):
    """{id: spec} for every *.json in directory, each validated; ids are unique by file name."""
    specs = {}
    for path in sorted(Path(directory).glob("*.json")):
        spec = validate(json.loads(path.read_text()), path.name)
        specs[spec["id"]] = spec
    return specs


def status(spec):
    """defined, fixture-ok, live-validated or draft: the spec's recorded status, with fixture-ok when the examples hold."""
    if spec["status"] in ("draft", "live-validated"):
        return spec["status"]
    return "fixture-ok" if fixture_ok(spec) else "defined"
