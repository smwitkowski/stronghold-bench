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

from eval.league import paid_policy, scaffold_fields
from eval.verify import read_log, verify as verify_log

from . import commitments, effective_spec, evaluate, heldout_commitment, scenario_bytes, scenario_name, scored_state, variant

FAILURES = ("none", "wall_clock", "budget", "forfeit", "no_summary", "technical", "integrity")


class RunError(ValueError):
    pass


def slug(policy):
    return re.sub(r"[^a-z0-9]+", "-", policy.lower()).strip("-")


def resolve_policy(spec, policy):
    """('scripted', bot name) or ('llm' / 'repl', model). scripted:positive / scripted:negative name the challenge's own."""
    kind, _, name = policy.partition(":")
    if kind == "scripted":
        from .policies import POLICIES
        name = spec["policies"].get(name, name)
        if name not in POLICIES:
            raise RunError(f"unknown scripted policy {name!r}")
        return kind, name
    if kind in ("llm", "repl") and name:
        return kind, name
    raise RunError("policy must be scripted:<name>, llm:<model> or repl:<model>")


def brief_prompt(spec, player=1, notebook=None):
    """The LLM seat's system prompt: the unchanged default prompt plus the challenge brief (Arena and Campaign prompts,
    and their hash, are untouched). notebook (eval.skills.practice): text carried in from earlier attempts, "" for an
    empty one; None, the default, leaves the prompt as it was before notebooks existed."""
    from env.opponents import default_system_prompt
    return (default_system_prompt(player) + "\n\nSkills challenge " + spec["id"] + ": " + spec["brief"]
            + (f" After tick {spec['handoff_tick']} you can no longer give orders; the game runs on to tick {spec['end_tick']}."
               if spec.get("handoff_tick") else "")
            + ("" if notebook is None else "\n\nYour notebook, written after earlier attempts:\n" + (notebook or "(empty)")))


def _agent(spec, kind, name, *, meter=None, transcript=None, match_id=None, llm_options=None, notebook=None):
    if kind == "scripted":
        from .policies import POLICIES
        return POLICIES[name](player=1)
    from env.opponents import make_opponent
    scenario = json.loads(scenario_bytes(spec, {"id": "public", "seed": spec["seed"]}))
    return make_opponent(f"{kind}:{name}", player=1, meter=meter, scenario=scenario, transcript_path=transcript,
                         match_id=match_id, system_prompt=brief_prompt(spec, notebook=notebook), **(llm_options or {}))


def _policy_commands():
    from bridge.commands import SPECS
    return frozenset(SPECS) - {"end_turn"} | {"map"}  # map: the SDK's alias of ascii_map


def turn_client(client):
    """(proxy, close) for one policy turn. The proxy offers only the bridge's read and order commands, as SDK methods or
    through _call (by position or cmd=); never end_turn (the runner alone ends turns), reset, close, the transport or
    the client itself, which lives only in this closure. close() refuses every later call, so a policy that keeps the
    proxy past its step gets a RunError. In-process code can still dig the client out of the closure: this narrows the
    interface, and the signed-log advance check (advance_check) is what catches a turn the runner did not end."""
    allowed, state = _policy_commands(), {"open": True}

    def guard(name):
        if not state["open"]:
            raise RunError(f"turn is over: {name} refused (a policy kept its client past step)")
        if type(name) is not str or name not in allowed:
            raise RunError(f"{name!r} is not a policy command (the runner alone ends turns)")

    def call(*args, **kwargs):
        if args:
            cmd, rest = args[0], args[1:]
        else:
            cmd, rest = kwargs.pop("cmd", None), ()
        if rest:
            raise RunError("_call takes the command name and keyword arguments only")
        guard(cmd)
        return client._call(cmd, **kwargs)

    class Turn:
        __slots__ = ()

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            if name == "_call":
                guard("state")  # open check only; the command is checked per call
                return call
            guard(name)
            method = getattr(client, name)

            def bound(*args, **kwargs):
                guard(name)
                return method(*args, **kwargs)
            return bound

    def close():
        state["open"] = False
    return Turn(), close


def play(spec, agent, clients, stressor, *, max_seconds=None, clock=time.monotonic, progress=None):
    """Drive the match to its end. Returns (outcome or None, failure class, agent slices played). Each policy steps on a
    turn_client that is closed before the runner ends the turn, so it cannot act after its step (or after handoff).
    progress["end_turns"] counts the runner's seat-1 end_turns that returned; each must close the next slice in turn,
    or the run stops with a RunError (a turn advanced outside the runner)."""
    progress = {} if progress is None else progress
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
        turn = {p: turn_client(clients[p]) for p in steps}
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                for future in [pool.submit(bot.step, turn[p][0]) for p, bot in steps.items()]:
                    future.result()
        except MalformedTurnForfeit:
            return None, "forfeit", acted
        except ValueError as exc:
            if str(exc).startswith("league budget exceeded"):
                return None, "budget", acted
            raise
        finally:
            for _, close in turn.values():
                close()
        acted += acting
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {p: pool.submit(client.end_turn) for p, client in clients.items()}
            responses = {p: f.result() for p, f in futures.items()}
        progress["end_turns"] = progress.get("end_turns", 0) + 1
        if responses[1].get("slice") != progress["end_turns"] - 1:
            raise RunError(f"the runner's end_turn {progress['end_turns']} closed slice {responses[1].get('slice')}: "
                           "a turn was advanced outside the runner")
        for p, bot in steps.items():
            bot.resolved(responses[p])
        tick += responses[1]["ticks_run"]
        if responses[1].get("match_over"):
            return responses[1]["match_over"], "none", acted


RUN_NAME = re.compile(r"[a-z0-9-]+\.[a-z0-9]+\.[a-z0-9-]+")


def public_ids(spec):
    return {"public"} | {v["id"] for v in spec["variants"]["public"]}


def heldout_file(spec, data, *, verifying=False):
    """The parsed held-out file, after its raw bytes' SHA-256 matched the spec's commitment (RunError otherwise)."""
    if not isinstance(data, (bytes, bytearray)):
        raise RunError("the held-out file is passed as its raw bytes")
    allowed = commitments(spec) if verifying else (spec["variants"]["heldout_commitment"],)
    if heldout_commitment(data) not in allowed:
        raise RunError("held-out file does not match the challenge's commitment")
    return json.loads(data)


def _reserve(output, run_id):
    """Claim the run name for this launch (O_EXCL), before any output check; released when the row is appended."""
    lock = output / f".{run_id}.lock"
    try:
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    except FileExistsError:
        raise RunError(f"{run_id} is reserved by another launch in {output} (if none is running, remove {lock.name})") from None
    return lock


def check_ledger(output, ledger):
    """A shared ledger may not be one of the files a run writes or deletes in its output directory."""
    output, ledger = Path(output).resolve(), Path(ledger).resolve()
    if output in ledger.parents and ledger != output / "spend.jsonl":
        raise RunError("a ledger inside the output directory must be its spend.jsonl")


def run(spec, variant_id, policy, output, *, heldout=None, image=None, container_factory=None, max_seconds=3600,
        budget=None, prices=None, llm_options=None, notebook=None, ledger=None):
    """Play one challenge variant with one policy; write <run>.jsonl (signed episode), keys/<run>.key (eval.league's
    save_key: directory 0700, file 0600, never replaced), <run>.replay.jsonl (best effort) and append a row to
    results.jsonl. Returns the row. heldout is the private file's raw bytes; they must match the spec's commitment.
    The run name is reserved exclusively from before the output check until the row is appended. The row's result comes
    from the signed log alone (signed_result), so a cleanup failure is recorded beside it without changing it.
    notebook: see brief_prompt; the row carries its SHA-256. ledger: a spend file shared by several runs under one
    budget (default: the output directory's own spend.jsonl)."""
    kind, name = resolve_policy(spec, policy)
    if paid_policy(policy) and (budget is None or not prices):
        raise RunError(f"{kind}: policies are paid runs and need --budget and --prices")
    if notebook is not None and kind != "llm":
        raise RunError("only llm: policies take a notebook")
    if kind == "repl" and paid_policy(policy) and name not in prices:
        raise RunError(f"missing explicit pricing for {name}")
    parsed = None if heldout is None else heldout_file(spec, heldout)
    var = variant(spec, variant_id, parsed)
    output = Path(output)
    check_ledger(output, ledger or output / "spend.jsonl")
    output.mkdir(parents=True, exist_ok=True)
    run_id = f"{spec['id']}.{var['id']}.{slug(policy)}"
    lock = _reserve(output, run_id)
    try:
        return _run(spec, var, kind, name, policy, output, run_id, image, container_factory, max_seconds, budget, prices,
                    llm_options, notebook, ledger)
    finally:
        lock.unlink(missing_ok=True)


def _run(spec, var, kind, name, policy, output, run_id, image, container_factory, max_seconds, budget, prices,
         llm_options, notebook=None, ledger=None):
    episode, key = output / f"{run_id}.jsonl", output / "keys" / f"{run_id}.key"
    if os.path.lexists(episode) or os.path.lexists(key):
        raise RunError(f"{run_id} already has output in {output}")
    meter = None
    if paid_policy(policy):
        from eval.league import BudgetMeter
        meter = BudgetMeter(ledger or output / "spend.jsonl", budget, prices)
    spec = effective_spec(spec, var)
    stressor_spec = spec["stressor"]
    if container_factory is None:
        from env.container import BridgeContainer as container_factory
    row = {"challenge": spec["id"], "category": spec["category"], "variant": var["id"], "seed": var["seed"],
           "policy": policy, "resolved_policy": f"{kind}:{name}", "stressor": stressor_spec, "run": run_id,
           "handoff_tick": spec.get("handoff_tick"), "end_tick": spec["end_tick"], "image": image,
           "heldout": None if var["id"] in public_ids(spec) else spec["variants"]["heldout_commitment"]}
    if notebook is not None:
        row["notebook_sha256"] = hashlib.sha256(notebook.encode()).hexdigest()
    started = time.monotonic()
    played = {}
    with tempfile.TemporaryDirectory() as scen:
        os.chmod(scen, 0o755)
        Path(scen, scenario_name(spec, var["id"]) + ".json").write_bytes(scenario_bytes(spec, var))
        try:
            container = container_factory(scenario=scenario_name(spec, var["id"]), seed=var["seed"], image=image,
                                          scenario_dir=scen)
            from eval.league import save_key
            save_key(episode, container.log_key)  # before play, so an error log can be authenticated too
            _play_in(container, spec, kind, name, meter, output, run_id, stressor_spec, max_seconds, episode, played,
                     llm_options, notebook)
        except Exception as exc:  # the container would not start: no game result
            played.setdefault("error", type(exc).__name__)
    failure, acted, error, agent = (played.get(k, d) for k, d in
                                    (("failure", "technical"), ("acted", 0), ("error", None), ("agent", None)))
    row.update(wall_seconds=round(time.monotonic() - started, 1), agent_slices=acted, error=error,
               cleanup_error=played.get("cleanup_error"), agent_end_turns=played.get("end_turns", 0))
    row.update(scaffold_fields(policy, agent))
    if meter is not None or kind == "repl":
        row["cost"] = float(meter.cost) if meter else 0.0
        row["requests"] = getattr(agent, "request_count", 0)
    if not episode.exists() or not key.exists():
        row.update(status="error", failure_class="technical", error=error or "no signed episode", value=None,
                   passed=False, score=0.0, problems=[])
        _append(output / "results.jsonl", row)
        return row
    entries = read_log(episode)
    audit = verify_log(entries, key.read_text().strip())
    problems, derived = signed_result(spec, var, entries, audit, row["agent_end_turns"])
    row.update(derived, episode_sha256=hashlib.sha256(episode.read_bytes()).hexdigest(), log_valid=audit["valid"],
               problems=problems)
    if "status" not in derived:  # no signed summary: the runner says why
        row["status"] = "unfinished" if error is None and failure in ("wall_clock", "budget", "forfeit") else "error"
        row["failure_class"] = failure if row["status"] == "unfinished" else ("technical" if error else "no_summary")
    _append(output / "results.jsonl", row)
    return row


def _play_in(container, spec, kind, name, meter, output, run_id, stressor_spec, max_seconds, episode, out,
             llm_options=None, notebook=None):
    """Play the match inside the started container, then save its episode; results go into out (error: play failed;
    cleanup_error: stopping the container failed after the episode was saved)."""
    container.__enter__()
    clients = {}
    source = last_slice = None
    try:
        clients[1] = container.client(1)
        stressor = None
        if stressor_spec != "cpu":
            clients[2] = container.client(2)  # stressor none: seat 2 only ends its turns
        if stressor_spec.startswith("bot:"):
            from .policies import POLICIES
            stressor = POLICIES[stressor_spec[4:]](player=2)
        out["agent"] = _agent(spec, kind, name, meter=meter, transcript=output / f"{run_id}.p1.messages.jsonl",
                              match_id=run_id, llm_options=llm_options, notebook=notebook)
        _, out["failure"], out["acted"] = play(spec, out["agent"], clients, stressor, max_seconds=max_seconds,
                                               progress=out)
    except Exception as exc:
        out["error"] = type(exc).__name__
    finally:
        try:
            source, last_slice = _save_episode(container, episode)
            for client in clients.values():
                client.close()
        finally:
            try:
                try:
                    if kind == "repl" and "agent" in out:
                        out["agent"].close()
                finally:
                    container.__exit__(None, None, None)
            except Exception as exc:
                out["cleanup_error"] = type(exc).__name__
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


# ---- what the signed log decides --------------------------------------------------------------------------------------

def handoff_check(entries, handoff_tick, seat=1):
    """(handoff slice, violations): the first slice opening at or after handoff_tick, and every agent-seat row in it or
    later other than end_turn: accepted submissions, executions, and any input but end_turn. A slice opens at the tick
    the previous slice closed (slice 0 at the start tick), so the slice left open by a truncated log counts too."""
    if handoff_tick is None or not entries or entries[0].get("kind") != "start":
        return None, []
    openings = {0: entries[0]["tick"]}
    for e in entries:
        if e.get("kind") == "slice" and type(e.get("slice")) is int:
            openings[e["slice"] + 1] = e["tick"]
    handoff = min((s for s, t in openings.items() if t >= handoff_tick), default=None)
    if handoff is None:
        return None, []
    bad = [e["seq"] for e in entries if e.get("player") == seat and type(e.get("slice")) is int and e["slice"] >= handoff
           and ((e.get("kind") == "input" and e.get("cmd") != "end_turn")
                or (e.get("kind") in ("submission", "command") and e.get("ok") is True))]
    return handoff, bad


def advance_check(entries, end_turns=None):
    """Problems with how the signed log's slices advanced. Every end_turn must ask for the full slice (max_ticks equal to
    the scenario's slice_ticks: the runner never asks for less). Slices must close in order, each starting where the
    last closed, exactly where the referee would have stopped them: at the full slice (or the tick budget), or earlier
    only on a signed alert. The referee checks after every tick and stops a slice at the later of its first alert for a
    seat that isn't the AI seat and alert_min_ticks into the slice; that alert is signed as a match_alert event before
    the slice record. Either non-AI seat's alert stops the shared slice, so seat 2's excuses seat 1's early close unless
    seat 2 is the CPU. A match that ends may close its slice sooner. With end_turns (the runner's own count of seat-1
    end_turns), the log's seat-1 end_turns must number exactly that: an extra full-length advance by anyone else is
    otherwise indistinguishable in the log."""
    if not entries or entries[0].get("kind") != "start":
        return []
    cfg = entries[0].get("scenario") or {}
    size, budget, alert = cfg.get("slice_ticks"), entries[0].get("tick_budget"), cfg.get("alert_min_ticks", 100)
    ai_seat = cfg.get("ai_seat")
    if type(size) is not int or type(alert) is not int:
        return ["start record has no slice_ticks or alert_min_ticks"]
    problems = [f"end_turn row {e['seq']} asks for max_ticks {e.get('max_ticks')!r}, not the slice's {size}"
                for e in entries if e.get("kind") == "end_turn" and e.get("max_ticks") != size]
    tick, index, alerts, over = entries[0]["tick"], 0, [], None
    for e in entries:
        if e.get("kind") == "event" and e.get("type") == "match_alert":
            alerts.append(e)
            continue
        if e.get("kind") != "slice":
            continue
        if over is not None:
            problems.append(f"slice row {e['seq']} follows slice {over['slice']}, which ended the match")
            break
        run, close = e.get("ticks_run"), e.get("tick")
        # the engine advances a tick before it observes, so an alert of this slice is stamped after its opening tick
        stale = [a["seq"] for a in alerts if type(a.get("tick")) is not int or type(close) is not int
                 or not tick < a["tick"] <= close]
        if stale:
            problems.append(f"match_alert rows {stale[:10]} are stamped outside slice {index} (ticks {tick}-{close}]")
            break
        eligible = [a["tick"] for a in alerts if a.get("player") in (1, 2) and a.get("player") != ai_seat]
        end = tick + (size if budget is None else min(size, budget - tick))
        if eligible:
            end = min(end, max(min(eligible), tick + alert))
        if e.get("slice") != index or type(run) is not int or close != tick + run or \
                (close != end if not e.get("match_over") else not tick < close <= end):
            why = f"its first eligible signed alert stops it at {end}" if eligible else "no signed alert stops it early"
            problems.append(f"slice row {e['seq']} (slice {e.get('slice')}, {run} ticks to {close}) is off the "
                            f"schedule: slice {index} opened at {tick} must close at {end} ({why})")
            break
        if e.get("match_over"):
            over = e
        tick, index, alerts = close, index + 1, []
    if over is not None:
        ends = [e for e in entries if e.get("kind") == "match_end"]
        if len(ends) != 1 or ends[0].get("tick") != over["tick"] or ends[0].get("outcome") != over["match_over"]:
            problems.append(f"slice {over['slice']} ended the match at {over['tick']}, but the signed match_end "
                            "disagrees on the tick or outcome")
    signed = sum(1 for e in entries if e.get("kind") == "end_turn" and e.get("player") == 1)
    if end_turns is not None and signed != end_turns:
        problems.append(f"seat 1 ended {signed} turns in the signed log, the runner ended {end_turns}: "
                        "a turn was advanced outside the runner")
    return problems


def signed_result(spec, var, entries, audit, end_turns=None):
    """(integrity problems, derived row fields), from the signed log alone. Integrity: the log's own checks, the start
    record against the spec and variant, the handoff, and the stressor's seat. With a signed summary and no problem the
    run is finished and passed and score follow from the objective; with a problem it is an integrity error (never
    passed); without a summary it is incomplete (never passed, score 0) and the runner names the failure."""
    problems = [f"log: {e}" for e in audit["errors"]]
    raw = scenario_bytes(spec, var)
    scenario_sha = hashlib.sha256(raw).hexdigest()
    start = entries[0] if entries and entries[0].get("kind") == "start" else None
    if start is None:
        problems.append("no start record")
    else:
        expect = {"scenario_name": scenario_name(spec, var["id"]), "seed": var["seed"], "tick_budget": spec["end_tick"],
                  "scenario_sha256": scenario_sha}
        problems += [f"start {f} is {start.get(f)!r}, expected {v!r}" for f, v in expect.items() if start.get(f) != v]
    handoff, bad = handoff_check(entries, spec.get("handoff_tick"))
    if bad:
        problems.append(f"agent-seat orders or reads after the handoff slice {handoff}: rows {bad[:10]}")
    problems += advance_check(entries, end_turns)
    seat2 = [e["seq"] for e in entries if e.get("player") == 2 and e.get("kind") == "input" and e.get("cmd") != "end_turn"]
    stressor = spec["stressor"]
    if stressor in ("none", "cpu") and seat2:
        problems.append(f"stressor {stressor}, but seat 2 sent inputs: rows {seat2[:10]}")
    if stressor.startswith("bot:") and not seat2 and any(e.get("kind") == "slice" for e in entries):
        problems.append(f"stressor {stressor}, but seat 2 sent nothing but end_turn (the bot is runner provenance)")
    state = scored_state(entries) if audit["valid"] else None
    result = evaluate(spec["objective"], state)
    derived = {"seed": var["seed"], "scenario_sha256": scenario_sha, "value": result["value"], "gates": result["gates"],
               "scored_tick": state["tick"] if state else None, "outcome": state["outcome"] if state else None}
    if problems:
        derived.update(status="error", failure_class="integrity", passed=False, score=0.0)
    elif state is not None:
        derived.update(status="finished", failure_class="none", passed=result["pass"], score=result["score"])
    else:
        derived.update(passed=False, score=0.0)
    return problems, derived


# ---- verify ---------------------------------------------------------------------------------------------------------

def verify_run(spec, row, directory, heldout=None, allow_legacy_count=False):
    """Re-check one result row against its signed episode. Returns a list of problems (empty: verified). heldout is the
    private file's raw bytes: a held-out row needs it, its SHA-256 must equal the spec's commitment, and the row must
    carry that commitment (a public row carries none)."""
    directory = Path(directory)
    problems = []
    if not isinstance(row.get("run"), str) or RUN_NAME.fullmatch(row["run"]) is None:
        return ["malformed run name"]
    if row.get("challenge") != spec["id"] or row["run"] != f"{spec['id']}.{row.get('variant')}.{slug(str(row.get('policy')))}":
        return ["run name, challenge, variant and policy disagree"]
    parsed = None
    if row["variant"] not in public_ids(spec):
        if heldout is None:
            return ["held-out row: the held-out file is needed to verify it"]
        try:
            parsed = heldout_file(spec, heldout, verifying=True)
        except RunError as exc:
            return [str(exc)]
        if row.get("heldout") != heldout_commitment(heldout):
            problems.append("held-out row does not carry the spec's commitment")
    elif row.get("heldout") is not None:
        problems.append("public row carries a held-out commitment")
    try:
        var = variant(spec, row["variant"], parsed)
    except ValueError as exc:
        return problems + [str(exc)]
    spec = effective_spec(spec, var)
    for field, value in (("stressor", spec["stressor"]), ("handoff_tick", spec.get("handoff_tick")),
                         ("end_tick", spec["end_tick"]), ("category", spec["category"])):
        if row.get(field) != value:
            problems.append(f"row {field} is {row.get(field)!r}, the spec says {value!r}")
    episode, key = directory / f"{row['run']}.jsonl", directory / "keys" / f"{row['run']}.key"
    if not episode.exists():
        return problems + ["episode missing"]
    data = episode.read_bytes()
    if row.get("episode_sha256") != hashlib.sha256(data).hexdigest():
        problems.append("episode SHA-256 differs from the result row")
    entries = read_log(episode)
    if key.exists():
        audit, authenticated = verify_log(entries, key.read_text().strip()), True
    else:
        from eval.replay import unauthenticated
        audit, authenticated = unauthenticated(entries), False
    count = row.get("agent_end_turns")
    if "agent_end_turns" not in row:
        if not allow_legacy_count:
            problems.append("integrity: the row has no agent_end_turns (the runner's end_turn count), so a turn advanced "
                            "outside the runner can't be ruled out; rows written before the count was recorded verify "
                            "only with allow_legacy_count (--allow-legacy-count)")
    elif type(count) is not int or count < 0:
        problems.append(f"row agent_end_turns is {count!r}")
        count = -1
    signed_problems, derived = signed_result(spec, var, entries, audit, count)
    problems += signed_problems
    if row.get("log_valid") is not audit["valid"]:
        problems.append(f"log_valid recomputed as {audit['valid']}, row has {row.get('log_valid')!r}")
    for field, value in derived.items():
        if row.get(field) != value:
            problems.append(f"{field} recomputed as {value!r}, row has {row.get(field)!r}")
    if "status" not in derived and (row.get("status"), row.get("failure_class")) not in INCOMPLETE:
        problems.append(f"no signed summary, but the row says {row.get('status')!r}/{row.get('failure_class')!r}")
    if not authenticated:
        problems.append("UNAUTHENTICATED: no key file; chain and MAC shapes only")
    return problems


INCOMPLETE = {("unfinished", f) for f in ("wall_clock", "budget", "forfeit")} | {("error", "technical"),
                                                                                  ("error", "no_summary")}


def verify_dir(directory, specs, heldout=None, allow_legacy_count=False):
    """[(row, problems)] for every row of directory/results.jsonl."""
    directory = Path(directory)
    out = []
    for row in read_log(directory / "results.jsonl"):
        spec = specs.get(row.get("challenge"))
        out.append((row, ["unknown challenge"] if spec is None else verify_run(spec, row, directory, heldout, allow_legacy_count)))
    return out


def load_heldout(path):
    """The held-out file's raw bytes (run and verify check their SHA-256 against each spec's commitment)."""
    return Path(path).read_bytes()
