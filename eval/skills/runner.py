"""Run one challenge in an owned bridge container, and verify a directory of runs from its signed logs.

Handoff is runner-side (no protocol change): the agent seat (1) plays every slice that opens before handoff_tick and
afterwards only ends its turns until the match ends at end_tick (tick_budget). verify proves it from the signed log.
"""
import hashlib
import json
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from eval.verify import read_log, verify as verify_log

from . import evaluate, heldout_commitment, scenario_bytes, scenario_name, scored_state, variant

FAILURES = ("none", "wall_clock", "budget", "forfeit", "no_summary", "technical")


class RunError(ValueError):
    pass


def slug(policy):
    return re.sub(r"[^a-z0-9]+", "-", policy.lower()).strip("-")


def resolve_policy(spec, policy):
    """('scripted', bot name) or ('llm', model). scripted:positive / scripted:negative name the challenge's own."""
    kind, _, name = policy.partition(":")
    if kind == "scripted":
        from .policies import POLICIES
        name = spec["policies"].get(name, name)
        if name not in POLICIES:
            raise RunError(f"unknown scripted policy {name!r}")
        return kind, name
    if kind == "llm" and name:
        return kind, name
    raise RunError("policy must be scripted:<name> or llm:<model>")


def brief_prompt(spec, player=1):
    """The LLM seat's system prompt: the unchanged default prompt plus the challenge brief (Arena and Campaign prompts,
    and their hash, are untouched)."""
    from env.opponents import default_system_prompt
    return (default_system_prompt(player) + "\n\nSkills challenge " + spec["id"] + ": " + spec["brief"]
            + (f" After tick {spec['handoff_tick']} you can no longer give orders; the game runs on to tick {spec['end_tick']}."
               if spec.get("handoff_tick") else ""))


def _agent(spec, kind, name, *, meter=None, transcript=None, match_id=None, llm_options=None):
    if kind == "scripted":
        from .policies import POLICIES
        return POLICIES[name](player=1)
    from env.opponents import LLMOpponent
    scenario = json.loads(scenario_bytes(spec, {"id": "public", "seed": spec["seed"]}))
    return LLMOpponent(name, player=1, meter=meter, scenario=scenario, transcript_path=transcript, match_id=match_id,
                       system_prompt=brief_prompt(spec), **(llm_options or {}))


def play(spec, agent, clients, stressor, *, max_seconds=None, clock=time.monotonic):
    """Drive the match to its end. Returns (outcome or None, failure class, agent slices played)."""
    handoff = spec.get("handoff_tick")
    tick = clients[1].state()["tick"]  # a read, before slice 0: the opening tick of the first slice
    start, acted = clock(), 0
    from env.opponents import MalformedTurnForfeit
    while True:
        if max_seconds is not None and clock() - start >= max_seconds:
            return None, "wall_clock", acted
        acting = handoff is None or tick < handoff
        steps = {}
        if acting:
            steps[1] = agent
        if stressor is not None:
            steps[2] = stressor
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                for future in [pool.submit(bot.step, clients[p]) for p, bot in steps.items()]:
                    future.result()
        except MalformedTurnForfeit:
            return None, "forfeit", acted
        except ValueError as exc:
            if str(exc).startswith("league budget exceeded"):
                return None, "budget", acted
            raise
        acted += acting
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {p: pool.submit(client.end_turn) for p, client in clients.items()}
            responses = {p: f.result() for p, f in futures.items()}
        for p, bot in steps.items():
            bot.resolved(responses[p])
        tick += responses[1]["ticks_run"]
        if responses[1].get("match_over"):
            return responses[1]["match_over"], "none", acted


def run(spec, variant_id, policy, output, *, heldout=None, image=None, container_factory=None, max_seconds=3600,
        budget=None, prices=None, llm_options=None):
    """Play one challenge variant with one policy; write <run>.jsonl (signed episode), keys/<run>.key (eval.league's
    save_key: directory 0700, file 0600, never replaced), <run>.replay.jsonl (best effort) and append a row to
    results.jsonl. Returns the row."""
    kind, name = resolve_policy(spec, policy)
    if kind == "llm" and (budget is None or not prices):
        raise RunError("llm: policies are paid runs and need --budget and --prices")
    var = variant(spec, variant_id, heldout)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    run_id = f"{spec['id']}.{var['id']}.{slug(policy)}"
    episode = output / f"{run_id}.jsonl"
    key = output / "keys" / f"{run_id}.key"
    if os.path.lexists(episode) or os.path.lexists(key):
        raise RunError(f"{run_id} already has output in {output}")
    meter = None
    if kind == "llm":
        from eval.league import BudgetMeter
        meter = BudgetMeter(output / "spend.jsonl", budget, prices)
    stressor_spec = spec["stressor"]
    if container_factory is None:
        from env.container import BridgeContainer as container_factory
    row = {"challenge": spec["id"], "category": spec["category"], "variant": var["id"], "seed": var["seed"],
           "policy": policy, "resolved_policy": f"{kind}:{name}", "stressor": stressor_spec, "run": run_id,
           "handoff_tick": spec.get("handoff_tick"), "end_tick": spec["end_tick"], "image": image}
    started = time.monotonic()
    played = {}
    with tempfile.TemporaryDirectory() as scen:
        os.chmod(scen, 0o755)
        raw = scenario_bytes(spec, var)
        Path(scen, scenario_name(spec, var["id"]) + ".json").write_bytes(raw)
        try:
            container = container_factory(scenario=scenario_name(spec, var["id"]), seed=var["seed"], image=image,
                                          scenario_dir=scen)
            from eval.league import save_key
            save_key(episode, container.log_key)  # before play, so an error log can be authenticated too
            _play_in(container, spec, kind, name, meter, output, run_id, llm_options, stressor_spec, max_seconds,
                     episode, played)
        except Exception as exc:  # the container would not start or stop: no game result
            played.setdefault("error", type(exc).__name__)
        failure, acted, error, agent = (played.get(k, d) for k, d in
                                        (("failure", "technical"), ("acted", 0), ("error", None), ("agent", None)))
    row["wall_seconds"] = round(time.monotonic() - started, 1)
    row["agent_slices"] = acted
    if meter is not None:
        row["cost"] = float(meter.cost)
        row["requests"] = getattr(agent, "request_count", 0)
    if not episode.exists():
        row.update(status="error", failure_class="technical", error=error or "no signed episode", objective=None,
                   value=None, passed=False, score=0.0)
        _append(output / "results.jsonl", row)
        return row
    entries = read_log(episode)
    audit = verify_log(entries, key.read_text().strip())
    state = scored_state(entries)
    result = evaluate(spec["objective"], state)
    if error is not None:
        status = "error"
    elif failure != "none":
        status = "unfinished"
    elif state is None:
        status, failure = "error", "no_summary"
    else:
        status = "finished"
    row.update(status=status, failure_class="technical" if error else failure, error=error,
               episode_sha256=hashlib.sha256(episode.read_bytes()).hexdigest(), log_valid=audit["valid"],
               scored_tick=state["tick"] if state else None, outcome=state["outcome"] if state else None,
               value=result["value"], passed=result["pass"], score=result["score"], gates=result["gates"],
               scenario_sha256=hashlib.sha256(raw).hexdigest(),
               heldout=None if heldout is None or var["id"] == "public" or any(v["id"] == var["id"] for v in spec["variants"]["public"])
               else spec["variants"]["heldout_commitment"])
    if status != "finished":
        row.update(passed=False, score=0.0)
    _append(output / "results.jsonl", row)
    return row


def _play_in(container, spec, kind, name, meter, output, run_id, llm_options, stressor_spec, max_seconds, episode, out):
    """Play the match inside the started container, then save its episode; results go into out."""
    with container:
        clients = {}
        try:
            clients[1] = container.client(1)
            stressor = None
            if stressor_spec != "cpu":
                clients[2] = container.client(2)  # stressor none: seat 2 only ends its turns
            if stressor_spec.startswith("bot:"):
                from .policies import POLICIES
                stressor = POLICIES[stressor_spec[4:]](player=2)
            out["agent"] = _agent(spec, kind, name, meter=meter, transcript=output / f"{run_id}.p1.messages.jsonl",
                                  match_id=run_id, llm_options=llm_options)
            _, out["failure"], out["acted"] = play(spec, out["agent"], clients, stressor, max_seconds=max_seconds)
        except Exception as exc:
            out["error"] = type(exc).__name__
        finally:
            source, last_slice = _save_episode(container, episode)
            for client in clients.values():
                client.close()
        if source is not None:
            from eval.league import _export_replay
            _export_replay(container, source, episode, last_slice)


def _save_episode(container, episode):
    """Publish the container's one valid signed episode to `episode` (eval.league's _publish: temporary file, then
    rename). Returns (the container's episode file name, its last slice number), or (None, None) if there is no single
    valid episode. Never raises."""
    from eval.league import _publish
    try:
        with tempfile.TemporaryDirectory() as tmp:
            container.logs(tmp)
            found = [p for p in Path(tmp).rglob("episode-*.jsonl") if verify_log(p, container.log_key)["valid"]]
            if len(found) != 1:
                return None, None
            _publish(found[0], episode)
            return found[0].name, max((r["slice"] for r in read_log(episode) if r.get("kind") == "slice"), default=None)
    except Exception:
        return None, None


def _append(path, row):
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, sort_keys=True) + "\n")


# ---- verify ---------------------------------------------------------------------------------------------------------

def handoff_check(entries, handoff_tick, seat=1):
    """(handoff slice, violations): the first slice opening at or after handoff_tick (None if none did), and every
    agent-seat row after it other than end_turn: accepted submissions, executions, and any input but end_turn."""
    if handoff_tick is None:
        return None, []
    opening, slices = entries[0]["tick"], {}
    for e in entries:
        if e.get("kind") == "slice":
            slices[e["slice"]] = opening
            opening = e["tick"]
    handoff = next((s for s, t in sorted(slices.items()) if t >= handoff_tick), None)
    if handoff is None:
        return None, []
    bad = [e["seq"] for e in entries if e.get("player") == seat and type(e.get("slice")) is int and e["slice"] >= handoff
           and ((e.get("kind") == "input" and e.get("cmd") != "end_turn")
                or (e.get("kind") in ("submission", "command") and e.get("ok") is True))]
    return handoff, bad


def verify_run(spec, row, directory, heldout=None):
    """Re-check one result row against its signed episode. Returns a list of problems (empty: verified)."""
    directory = Path(directory)
    problems = []
    if not isinstance(row.get("run"), str) or re.fullmatch(r"[a-z0-9-]+\.[a-z0-9]+\.[a-z0-9-]+", row["run"]) is None:
        return ["malformed run name"]
    episode, key = directory / f"{row['run']}.jsonl", directory / "keys" / f"{row['run']}.key"
    if not episode.exists():
        return ["episode missing"]
    data = episode.read_bytes()
    if row.get("episode_sha256") != hashlib.sha256(data).hexdigest():
        problems.append("episode SHA-256 differs from the result row")
    entries = read_log(episode)
    if key.exists():
        audit = verify_log(entries, key.read_text().strip())
        authenticated = True
    else:
        from eval.replay import unauthenticated
        audit, authenticated = unauthenticated(entries), False
    problems += [f"log: {e}" for e in audit["errors"]]
    if not entries or entries[0].get("kind") != "start":
        return problems + ["no start record"]
    start = entries[0]
    try:
        var = variant(spec, row["variant"], heldout)
    except ValueError as exc:
        return problems + [str(exc)]
    raw = scenario_bytes(spec, var)
    expect = {"scenario_name": scenario_name(spec, var["id"]), "seed": var["seed"], "tick_budget": spec["end_tick"],
              "scenario_sha256": hashlib.sha256(raw).hexdigest()}
    for field, value in expect.items():
        if start.get(field) != value:
            problems.append(f"start {field} is {start.get(field)!r}, expected {value!r}")
    if heldout is not None and row.get("heldout") and row["heldout"] != spec["variants"]["heldout_commitment"]:
        problems.append("held-out commitment differs from the spec")
    handoff, bad = handoff_check(entries, spec.get("handoff_tick"))
    if bad:
        problems.append(f"agent-seat orders or reads after the handoff slice {handoff}: rows {bad[:10]}")
    if spec["stressor"] == "none":
        idle = [e["seq"] for e in entries if e.get("player") == 2 and e.get("kind") == "input" and e.get("cmd") != "end_turn"]
        if idle:
            problems.append(f"stressor none, but seat 2 sent inputs: rows {idle[:10]}")
    state = scored_state(entries)
    result = evaluate(spec["objective"], state)
    if row.get("status") == "finished":
        if state is None:
            problems.append("finished row without a signed summary")
        for field, value in (("value", result["value"]), ("passed", result["pass"]), ("score", result["score"])):
            if row.get(field) != value:
                problems.append(f"{field} recomputed as {value!r}, row has {row.get(field)!r}")
    elif row.get("passed"):
        problems.append("an unfinished run is marked passed")
    if not authenticated:
        problems.append("UNAUTHENTICATED: no key file; chain and MAC shapes only")
    return problems


def verify_dir(directory, specs, heldout=None):
    """[(row, problems)] for every row of directory/results.jsonl."""
    directory = Path(directory)
    out = []
    for row in read_log(directory / "results.jsonl"):
        spec = specs.get(row.get("challenge"))
        out.append((row, ["unknown challenge"] if spec is None else verify_run(spec, row, directory, heldout)))
    return out


def load_heldout(path):
    """(parsed held-out file, its SHA-256)."""
    data = Path(path).read_bytes()
    return json.loads(data), heldout_commitment(data)
