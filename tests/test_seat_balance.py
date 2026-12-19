import json
import os

import pytest

from eval import seat_balance as gate


def stub_panel(monkeypatch, votes, *, valid=True, status="finished"):
    audits = {}
    monkeypatch.setenv("BENCH_IMAGE", "old")

    def run(games, directory, runner, **options):
        assert runner is gate.run_match and options["budget"] == 0
        assert os.environ["BENCH_IMAGE"] == "private"
        assert len(games) == len(votes)
        (directory / "keys").mkdir()
        results = directory / "results.jsonl"
        with results.open("w") as stream:
            for game, winner in zip(games, votes):
                assert game["p1"] == game["p2"] and game["match_id"].endswith("-1")
                match = game["match_id"]
                outcome = {"winner": winner}
                print(json.dumps(dict(game, status=status, winner=winner, outcome=outcome)), file=stream)
                (directory / "keys" / f"{match}.key").write_text(match)
                audits[match] = dict(valid=valid, outcome=outcome,
                                     start=dict(seed=game["seed"], scenario_name=game["scenario"]))
        return results

    def verify(path, key):
        assert path.stem == key
        return audits.pop(key)

    monkeypatch.setattr(gate, "run_league", run)
    monkeypatch.setattr(gate, "verify", verify)
    return audits


def args(directory):
    return ["--scenario", "arena", "--output", str(directory), "--image", "private"]


def test_panel(monkeypatch, tmp_path, capsys):
    audits = stub_panel(monkeypatch, [2] * 6 + [1, 2] * 3 + [None] * 6)
    assert gate.main(args(tmp_path)) == 1
    assert os.environ["BENCH_IMAGE"] == "old"
    assert not audits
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


@pytest.mark.parametrize("extra", [["--policies", "llm:paid"], ["--policies", "repl:paid"],
                                   ["--seeds", "1", "1"], ["--seeds", "0"], ["--alpha", "nan"]])
def test_invalid_panel(tmp_path, extra):
    with pytest.raises(SystemExit, match="2"):
        gate.main(args(tmp_path) + extra)


@pytest.mark.parametrize("options", [{"valid": False}, {"status": "unfinished"}])
def test_bad_evidence(monkeypatch, tmp_path, options):
    stub_panel(monkeypatch, [None] * 18, **options)
    with pytest.raises(ValueError):
        gate.main(args(tmp_path))
