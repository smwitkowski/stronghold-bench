import json
import os
import shutil
from contextlib import closing

import pytest

from bridge.referee import Log
from eval import seat_balance as gate


def signed_episode(directory, game, winner, *, seed=None, scenario=None, empty=False):
    match = game["match_id"]
    key = f" {match}\n".encode()
    (directory / "keys").mkdir(exist_ok=True)
    (directory / "keys" / f"{match}.key").write_bytes(key)
    outcome = {"winner": winner}
    with closing(Log(directory / f"{match}.jsonl", key)) as log:
        log.write("start", seed=seed or game["seed"], scenario_name=scenario or game["scenario"],
                  scenario={}, scenario_sha256="fixture", tick=0)
        if not empty:
            log.write("slice", slice=0, tick=200, fingerprint="fixture", match_over=outcome)
        log.write("match_end", outcome=outcome)
    return dict(game, status="finished", winner=winner, outcome=outcome)


def write_results(directory, rows):
    results = directory / "results.jsonl"
    results.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return results


def stub_panel(monkeypatch, votes, expected_seconds=600):
    monkeypatch.setenv("BENCH_IMAGE", "old")

    def run(games, directory, runner, **options):
        assert runner is gate.run_match and options["budget"] == 0
        assert options["max_seconds"] == expected_seconds
        assert os.environ["BENCH_IMAGE"] == "private"
        assert len(games) == len(votes)
        assert all(g["p1"] == g["p2"] and g["match_id"].endswith("-1") for g in games)
        return write_results(directory, [signed_episode(directory, g, w) for g, w in zip(games, votes)])

    monkeypatch.setattr(gate, "run_league", run)


def args(directory):
    return ["--scenario", "arena", "--output", str(directory), "--image", "private"]


def test_panel(monkeypatch, tmp_path, capsys):
    stub_panel(monkeypatch, [2] * 6 + [1, 2] * 3 + [None] * 6)
    assert gate.main(args(tmp_path)) == 1
    assert os.environ["BENCH_IMAGE"] == "old"
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].split() == ["rush", "0", "6", "0", "0.03125", "FAIL"]
    assert lines[2].split() == ["economy", "3", "3", "0", "1", "PASS"]
    assert lines[3].endswith("NO DECISIONS")


@pytest.mark.parametrize("votes,alpha,code", [
    ([1, 1], "0.01", 1), ([2, 2, None], "0.05", 0),
    ([1] * 7 + [2, None], "0.08", 1), ([1] * 7 + [2, None], "0.0703125", 0),
])
def test_threshold(monkeypatch, tmp_path, votes, alpha, code):
    stub_panel(monkeypatch, votes)
    seeds = [str(i + 1) for i in range(len(votes))]
    assert gate.main(args(tmp_path) + ["--policies", "rush", "--alpha", alpha, "--seeds", *seeds]) == code


def test_max_seconds_reaches_the_runner(monkeypatch, tmp_path):
    stub_panel(monkeypatch, [1, 2], expected_seconds=1800)
    assert gate.main(args(tmp_path) + ["--policies", "rush", "--seeds", "1", "2", "--max-seconds", "1800"]) == 0


@pytest.mark.parametrize("extra", [["--max-seconds", "0"], ["--policies", "llm:paid"], ["--policies", "repl:paid"],
                                   ["--seeds", "1", "1"], ["--seeds", "0"], ["--alpha", "nan"]])
def test_invalid_panel(tmp_path, extra):
    with pytest.raises(SystemExit, match="2"):
        gate.main(args(tmp_path) + extra)


def test_copied_episode_cannot_vote_for_two_policies(tmp_path):
    games = [gate.schedule([p, p], [1], "arena")[0] for p in ("rush", "economy")]
    results = write_results(tmp_path, [signed_episode(tmp_path, game, 2) for game in games])
    assert gate.verified_winners(games, results) == {"rush": [2], "economy": [2]}
    first, second = [g["match_id"] for g in games]
    for directory, suffix in [(tmp_path, ".jsonl"), (tmp_path / "keys", ".key")]:
        shutil.copyfile(directory / (first + suffix), directory / (second + suffix))
    with pytest.raises(ValueError, match="duplicate episode"):
        gate.verified_winners(games, results)


@pytest.mark.parametrize("options", [{"empty": True}, {"seed": 2}, {"scenario": "other"}])
def test_wrong_or_empty_signed_episode(tmp_path, options):
    game = gate.schedule(["rush", "rush"], [1], "arena")[0]
    row = signed_episode(tmp_path, game, 1, **options)
    match = game["match_id"]
    key = (tmp_path / "keys" / f"{match}.key").read_bytes()
    assert gate.verify(tmp_path / f"{match}.jsonl", key)["valid"]
    with pytest.raises(ValueError, match="invalid or mismatched"):
        gate.verified_winners([game], write_results(tmp_path, [row]))


@pytest.mark.parametrize("problem", ["missing", "duplicate", "extra", "unfinished", "outcome", "winner", "key"])
def test_bad_evidence(tmp_path, problem):
    game = gate.schedule(["rush", "rush"], [1], "arena")[0]
    row = signed_episode(tmp_path, game, 1)
    rows = [row]
    if problem == "missing":
        rows.clear()
    elif problem == "duplicate":
        rows.append(row)
    elif problem == "extra":
        rows.append(dict(row, match_id="unexpected"))
    elif problem == "unfinished":
        row["status"] = "unfinished"
    elif problem == "outcome":
        row["outcome"]["reason"] = "different"
    elif problem == "winner":
        row["winner"] = 2
    else:
        (tmp_path / "keys" / (game["match_id"] + ".key")).write_bytes(b"wrong")
    with pytest.raises(ValueError):
        gate.verified_winners([game], write_results(tmp_path, rows))


def test_runner_exception_restores_unset_image(monkeypatch, tmp_path):
    def fail(*args, **kwargs):
        assert os.environ["BENCH_IMAGE"] == "private"
        raise RuntimeError("runner failed")

    monkeypatch.delenv("BENCH_IMAGE", raising=False)
    monkeypatch.setattr(gate, "run_league", fail)
    with pytest.raises(RuntimeError, match="runner failed"):
        gate.main(args(tmp_path))
    assert "BENCH_IMAGE" not in os.environ


def test_nonempty_output(tmp_path, capsys):
    (tmp_path / "prior").touch()
    with pytest.raises(SystemExit, match="2"):
        gate.main(args(tmp_path))
    assert "new or empty output directory" in capsys.readouterr().err
