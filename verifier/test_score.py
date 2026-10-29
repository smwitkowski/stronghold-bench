"""Self-check for score.py on synthetic signed logs. Usage: python3 verifier/test_score.py"""
import hashlib
import hmac
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
from score import score  # noqa: E402

KEY = b"test-key"
PINS = {"exe_sha256": "e" * 64, "ucp3_version": "3.0.7", "module_sha256": "m" * 64, "save_sha256": "s" * 64}
EXPECTED = {"scenario_sha256": "abc", "baseline": 10.0, "oracle": 20.0, "metric": "mean_food_window",
            "params": {"first": 13, "last": 36}, "months": 36, "ticks_per_month": 800, "pins": PINS}


def write_log(entries):
    path = tempfile.mktemp(suffix=".jsonl")
    prev = ""
    with open(path, "w") as f:
        for seq, e in enumerate(entries):
            e = {"seq": seq, "prev": prev, **e}
            e["mac"] = prev = hmac.new(KEY, json.dumps(e, sort_keys=True).encode(), hashlib.sha256).hexdigest()
            f.write(json.dumps(e, sort_keys=True) + "\n")
    return path


def run(food=lambda k: 15.0, months=36, end=True, end_tick=28800, start=None):
    entries = [{"kind": "start", "scenario_sha256": "abc", "tick_budget": 28800, **PINS, **(start or {})}]
    entries += [{"kind": "event", "type": "month_end", "month": k, "tick": 800 * k, "food_produced": food(k)}
                for k in range(1, months + 1)]
    if end:
        entries.append({"kind": "end", "tick": end_tick, "months": months})
    return write_log(entries)


def rejects(path, why):
    try:
        score(EXPECTED, path, KEY)
    except ValueError as e:
        assert why in str(e), e
        return
    raise AssertionError(f"accepted a run that should fail: {why}")


def test_metric_is_mean_of_months_13_to_36():
    r = score(EXPECTED, run(food=lambda k: 1000.0 if k <= 12 else float(k)), KEY)
    assert r["raw"] == sum(range(13, 37)) / 24, r  # months 1-12 do not count
    assert r["complete"] == 1 and r["months"] == 36


def test_reward_is_normalized_between_nop_and_oracle():
    assert score(EXPECTED, run(food=lambda k: 15.0), KEY)["reward"] == 0.5
    assert score(EXPECTED, run(food=lambda k: 25.0), KEY)["reward"] == 1.0
    assert score(EXPECTED, run(food=lambda k: 5.0), KEY)["reward"] == 0.0


def test_incomplete_runs_rejected():
    rejects(run(end=False), "no end entry")
    rejects(run(end_tick=12000), "ended at tick 12000")
    rejects(run(months=35, end_tick=28800), "with 35 months")


def test_pinned_hashes_checked():
    for k in PINS:
        rejects(run(start={k: "tampered"}), k)


def test_forged_entry_rejected():
    path = run()
    lines = open(path).read().splitlines()
    e = json.loads(lines[20])
    e["food_produced"] = 999.0
    lines[20] = json.dumps(e, sort_keys=True)
    open(path, "w").write("\n".join(lines) + "\n")
    rejects(path, "chain broken")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok {t.__name__}")
    print("SCORE-TESTS PASS")
