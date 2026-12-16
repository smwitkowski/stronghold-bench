import hashlib
import json
import shutil

import pytest

from bridge.referee import Log
from eval import dataset as ds
from eval import results as res

A, B = "llm:a/x", "llm:b/y"


def signed(path, key, *, refused_first=True, winner=1):
    """A small bench-v2-style log: inputs with adjacent submissions (no input_seq), one refused, one read-only."""
    log = Log(path, key)
    log.write("start", scenario={"save": "map-a", "slice_ticks": 200}, scenario_name="pvp", seed=1, tick=0,
              scenario_sha256="1" * 64, exe_sha256="2" * 64, module_sha256="3" * 64 + ":" + "4" * 64,
              save_sha256="5" * 64, ucp3_version="3.0.7-" + "6" * 40)
    log.write("input", player=1, slice=0, cmd="build", args={"building": "granary", "x": 5, "y": 6, "reasoning": "CANARY-REASON"})
    log.write("submission", player=1, slice=0, cmd="build", stage="submit", ok=not refused_first,
              error=None if not refused_first else "cannot place granary at (5,6)")
    log.write("input", player=2, slice=0, cmd="recruit", args={"unit": "archer", "count": 2})
    log.write("submission", player=2, slice=0, cmd="recruit", stage="submit", ok=True, error=None)
    log.write("input", player=2, slice=0, cmd="state", args={})
    log.write("input", player=1, slice=1, cmd="move", args={"unit_ids": [3, 4, 5], "x": 10, "y": 11})
    log.write("submission", player=1, slice=1, cmd="move", stage="submit", ok=True, error=None)
    outcome = {"winner": winner, "reason": "lord dead"}
    log.write("slice", slice=0, tick=200, ticks_run=200, fingerprint="f" * 64, match_over=None)
    log.write("slice", slice=1, tick=400, ticks_run=200, fingerprint="e" * 64, match_over=outcome)
    log.write("match_end", tick=400, outcome=outcome)
    log.close()
    return path


def manifest(tmp_path):
    logs = tmp_path / "logs" / "c"
    logs.mkdir(parents=True)
    runs = []
    for i, (p1, p2, winner) in enumerate(((A, B, 1), (B, A, 2)), 1):
        path = signed(logs / f"m{i}.jsonl", b"CANARY-KEY", winner=winner)
        runs.append({"id": f"run-{i:03d}", "cohort": "c", "track": "arena", "in_results": True, "match_id": f"m{i}",
                     "dir": "c", "log": {"file": f"m{i}.jsonl", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                     "players": {"p1": p1, "p2": p2}, "scenario": "pvp", "seed": 1, "unit_id": "u", "status": "finished",
                     "winner": winner, "reason": "lord dead", "tiebreak": None, "slices": 2, "requests": 3,
                     "cost": {"actual_cost": 0.5, "source": res.COST_BASIS_LABELS[0]},
                     "verification": {"valid": True, "method": res.VERIFICATION_LABELS[0]},
                     "image": "crusader-base:bench-v2 sha256:" + "ab" * 32, "path": "/root/private/m.jsonl"})
    return {"runs": runs}, tmp_path / "logs"


@pytest.fixture
def built(tmp_path):
    m, logs = manifest(tmp_path)
    counts = ds.build(m, logs, tmp_path / "out")
    return tmp_path / "out", counts


def test_build_writes_accepted_orders_and_a_valid_dataset(built):
    out, counts = built
    assert counts == {"matches": 2, "orders": 4, "skills": 0, "replays": 0}
    assert ds.validate(out) == {"matches.jsonl": 2, "orders.jsonl": 4, "skills.jsonl": 0}
    matches = [json.loads(line) for line in (out / "matches.jsonl").read_text().splitlines()]
    orders = [json.loads(line) for line in (out / "orders.jsonl").read_text().splitlines()]
    assert matches[0]["orders_refused_p1"] == {"site blocked": 1} and matches[0]["orders_accepted_p1"] == 1
    assert matches[0]["pair_rated"] and matches[0]["pair_partner"] == "m2" and matches[0]["image_id"] == "ab" * 6
    # refused build and read-only state are left out; free text and id lists never appear
    assert [(o["cmd"], o["args"]) for o in orders if o["match_id"] == "m1"] == [
        ("recruit", {"unit": "archer", "count": 2}), ("move", {"unit_ids": 3, "x": 10, "y": 11})]
    text = "".join(p.read_text() for p in out.iterdir())
    assert "CANARY" not in text and "/root/" not in text
    assert "CC BY 4.0 (proposed; Stephen to confirm)" in (out / "README.md").read_text()
    assert (out / "skills.jsonl").read_text() == ""


def test_build_refuses_a_log_that_does_not_match_the_manifest(tmp_path):
    m, logs = manifest(tmp_path)
    m["runs"][0]["log"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="SHA-256"):
        ds.build(m, logs, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def _plant(out, tmp_path, name, change):
    """A copy of the dataset with one planted leak, re-hashed so only the content check can catch it."""
    copy = tmp_path / ("planted-" + name)
    shutil.copytree(out, copy)
    change(copy)
    ds.write_sums(copy)
    return copy


def _edit_row(file, index, update):
    def change(d):
        rows = [json.loads(line) for line in (d / file).read_text().splitlines()]
        update(rows[index])
        (d / file).write_text("".join(json.dumps(r) + "\n" for r in rows))
    return change


PLANTS = {
    "mac field": _edit_row("matches.jsonl", 0, lambda r: r.update(mac="f" * 64)),
    "mac value": _edit_row("orders.jsonl", 0, lambda r: r["args"].update(unit="ab" * 16)),
    "key field": _edit_row("matches.jsonl", 0, lambda r: r.update(log_key="k")),
    "key file": lambda d: (d / "m1.key").write_text("ab" * 32),
    "transcript field": _edit_row("matches.jsonl", 1, lambda r: r.update(messages=[{"role": "user", "content": "hi"}])),
    "transcript file": lambda d: (d / "m1.p1.messages.jsonl").write_text('{"role": "user"}\n'),
    "prompt field": _edit_row("orders.jsonl", 1, lambda r: r.update(prompt="You are a castle lord")),
    "prompt in args": _edit_row("orders.jsonl", 1, lambda r: r["args"].update(reasoning="I will rush")),
    "absolute path": _edit_row("matches.jsonl", 0, lambda r: r.update(cohort="/root/crusader-bench/logs/c")),
    "path in card": lambda d: (d / "README.md").write_text((d / "README.md").read_text() + "\nSee /Users/me/notes.md\n"),
    "email": _edit_row("matches.jsonl", 0, lambda r: r.update(pair_partner="someone@example.com")),
    "email in card": lambda d: (d / "README.md").write_text((d / "README.md").read_text() + "\nmail someone@example.com\n"),
    "game save": lambda d: (d / "bench-mvm-ltn-v1.sav").write_bytes(b"saved game"),
    "executable as jsonl": lambda d: (d / "replays").mkdir() or (d / "replays" / "x.replay.jsonl").write_bytes(b"MZ\x90\x00"),
    "nested where a scalar belongs": _edit_row("matches.jsonl", 0, lambda r: r.update(slices=[{"log_sha256": "ab" * 32}])),
    "hex outside a digest": _edit_row("matches.jsonl", 0, lambda r: r.update(unit_id="ab" * 32)),
}


@pytest.mark.parametrize("leak", sorted(PLANTS))
def test_validate_fails_closed_on_planted_leaks(built, tmp_path, leak):
    out, _ = built
    with pytest.raises(ValueError):
        ds.validate(_plant(out, tmp_path, leak.replace(" ", "-"), PLANTS[leak]))
    assert ds.main(["validate", str(tmp_path / ("planted-" + leak.replace(" ", "-")))]) == 1


def test_validate_checks_hashes_and_listing(built, tmp_path):
    out, _ = built
    ds.validate(out)
    (out / "matches.jsonl").write_text((out / "matches.jsonl").read_text())  # unchanged: still valid
    ds.validate(out)
    with (out / "orders.jsonl").open("a") as f:
        f.write("\n")
    with pytest.raises(ValueError, match="SHA-256"):
        ds.validate(out)
    ds.write_sums(out)
    (out / "extra.md").write_text("hi")
    with pytest.raises(ValueError, match="unlisted"):
        ds.validate(out)


def test_replays_must_already_be_public(tmp_path):
    from eval import replay_viewer as rv
    m, logs = manifest(tmp_path)
    src = tmp_path / "public"
    src.mkdir()
    rv.write_replay(rv._public_replay(rv.from_episode(logs / "c" / "m1.jsonl"), "m1"), src / "m1.replay.jsonl")
    out = tmp_path / "out"
    assert ds.build(m, logs, out, src)["replays"] == 1
    assert ds.validate(out)["replays/m1.replay.jsonl"] == 3

    def private_seat(d):
        rows = [json.loads(line) for line in (d / "replays" / "m1.replay.jsonl").read_text().splitlines()]
        rows[0]["seats"]["1"] = "llm:someone/private-model"
        rv.write_replay(rows, d / "replays" / "m1.replay.jsonl")
    with pytest.raises(ValueError, match="not a public replay"):
        ds.validate(_plant(out, tmp_path, "seat", private_seat))
