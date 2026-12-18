"""Exercise actual result writers, the rating boundary, and rehashed dataset leaks."""
import json
from pathlib import Path

import pytest

from env import opponents
from eval import dataset, league, ratings, results
from eval.skills import runner
from test_dataset import manifest, _edit_row, _plant, signed
from test_repl_opponent import Client, Game
from test_results import run
from test_skills_runner import spec, StubContainer


def test_mixed_scaffolds_in_separate_pairs():
    a, b, c, d = "llm:a/x", "llm:b/y", "repl:a/x", "repl:b/y"
    rows = [run(1, a, b), run(2, b, a), run(3, c, d, unit="u2"), run(4, d, c, unit="u2")]
    with pytest.raises(ValueError, match="cannot pool react and repl"):
        results.build({"runs": rows})
    with pytest.raises(ValueError, match="cannot pool"):
        ratings.rate([dict(r["players"], unit_id=r["unit_id"], winner=1) for r in rows])
    for row in rows[2:]:
        row["cohort"] = "python"
    assert [c["pairs"]["rated"] for c in results.build({"runs": rows}, resamples=1000)["arena"]] == [1, 1]


def test_mixed_seats_and_mislabeled_manifest():
    for row in (run(1, "llm:a/x", "repl:b/y"), dict(run(1, "llm:a/x", "llm:b/y"), scaffold="repl")):
        with pytest.raises(ValueError, match="cannot pool"):
            results.build({"runs": [row]})


@pytest.mark.parametrize("field,value", [
    ("code", "print(state())"), ("stdout", "hidden output"), ("stderr", "traceback"),
    ("sub_llm", [{"prompt": "private", "reply": "secret"}]),
])
def test_dataset_rejects_rehashed_repl_leaks(tmp_path, field, value):
    data, logs = manifest(tmp_path)
    for run_row in data["runs"]:
        run_row["players"] = {p: name.replace("llm:", "repl:") for p, name in run_row["players"].items()}
        for key in ("unit_id", "match_id"):
            run_row[key] = run_row[key].replace("llm%3A", "repl%3A")
    out = tmp_path / "out"
    dataset.build(data, logs, out)
    assert dataset.validate(out)["matches.jsonl"] == 2
    assert "repl:a/x" in (out / "matches.jsonl").read_text()
    for file in ("matches.jsonl", "orders.jsonl"):
        def plant(row):
            row.get("args", row)[field] = value
        planted = _plant(out, tmp_path, file, _edit_row(file, 0, plant))
        with pytest.raises(ValueError, match=field):
            dataset.validate(planted)


def test_skills_signed_run_and_private_traffic(spec, tmp_path):
    out = tmp_path / "runs"
    code = """print('private output')
assert llm_query('private question') == 'private answer'
submit_turn([dict(cmd='set_tax', level=1)], note='private plan')"""
    row = runner.run(spec, "public", "repl:test", out, container_factory=StubContainer,
                     budget=1, prices={"test": [1, 1]},
                     llm_options=dict(sandbox="subprocess", client=Client(code, code, code)))
    assert row["status"] == "finished" and row["agent_slices"] == 3
    assert runner.verify_dir(out, {spec["id"]: spec}) == [(row, [])]
    assert row["scaffold"] == "repl" and row["sandbox"] == "subprocess"
    assert len(row["prompt_hash"]) == 64 and row["sub_llm_calls"] == 3
    assert "private answer" in (out / f"{row['run']}.p1.messages.jsonl").read_text()
    for path in (out / "results.jsonl", out / f"{row['run']}.jsonl"):
        assert all(term not in path.read_text() for term in ("private", "submit_turn", "run_python"))


def test_repl_pricing_gate(spec, tmp_path):
    with pytest.raises(runner.RunError, match="budget"):
        runner.run(spec, "public", "repl:test", tmp_path)
    with pytest.raises(ValueError, match="pricing"):
        league.run_league(league.schedule(["repl:test", "nop"], [1]), tmp_path, league.run_match)


@pytest.mark.parametrize("opponent", ["cpu", "nop", "llm:test", "provider", "cleanup", "interrupt"])
def test_league_seat_fields(monkeypatch, tmp_path, opponent):
    failure = opponent if opponent in ("provider", "cleanup", "interrupt") else None
    if failure:
        opponent = "nop"

    class Seat(Game):
        def close(self):
            pass

        def end_turn(self):
            return {"results": [], "match_over": {"winner": 1}}

    class Container:
        log_key = "a"*64

        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def client(self, player):
            return Seat()

        def logs(self, directory):
            signed(Path(directory) / "episode-test.jsonl", self.log_key.encode())

    make = opponents.make_opponent
    agents = []

    def create(policy, **kwargs):
        if policy.startswith("repl:"):
            kwargs["sandbox"] = "subprocess"
            if policy == "repl:test":
                client = Client("llm_query('private'); submit_turn([])")
                original = client.create

                def request(**kw):
                    if failure == "provider" and len(client.requests) == 2:
                        raise ConnectionError("private")
                    response = original(**kw)
                    if kw["tools"] is None:
                        response.usage.prompt_tokens_details = {"cached_tokens": 4}
                    return response
                client.create = request
                kwargs["client"] = client
        elif policy.startswith("llm:"):
            kwargs["client"] = Client()
        agent = make(policy, **kwargs)
        if policy.startswith("llm:"):
            agent.step = lambda game: None
        if policy == "repl:test" and failure:
            if failure == "cleanup":
                close = agent.close

                def fail_close():
                    close()
                    raise RuntimeError("private")
                agent.close = fail_close
            else:
                step = agent.step

                def fail_step(game):
                    step(game)
                    if failure == "interrupt":
                        raise KeyboardInterrupt
                    step(game)
                agent.step = fail_step
        agents.append(agent)
        return agent

    monkeypatch.setattr("env.container.BridgeContainer", Container)
    monkeypatch.setattr(opponents, "make_opponent", create)
    policy = "repl:test" if opponent == "nop" else "repl:mock-scripted"
    row = dict(match_id="match", p1=policy, p2=opponent, seed=1,
               scenario="cpu-rat" if opponent == "cpu" else "pvp-ltn-fast")
    if failure == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            league.run_match(row, tmp_path / "match.jsonl",
                             meter=league.BudgetMeter(tmp_path / "spend.jsonl", 1, {"test": [1, 1]}))
        assert agents[0].session.worker is None
        return
    league.run_league([row], tmp_path, league.run_match, budget=1, prices={"test": [1, 1] if failure else [0, 0]},
                      continue_on_error=bool(failure))
    result = json.loads((tmp_path / "results.jsonl").read_text())
    seat = result["seats"]["1"]
    assert seat["scaffold"] == "repl" and seat["sub_llm_calls"] == int(policy == "repl:test")
    assert seat["sandbox"] == "subprocess" and seat["prompt_hash"] == agents[0].prompt_hash
    assert agents[0].session.worker is None
    if failure:
        assert result["status"] == "error" and "private" not in json.dumps(result)
        assert result["cost"] == result["actual_cost"] > 0 and result["requests"] == 1
        return
    assert result["cost"] == 0
    assert "run_python" in (tmp_path / "match.p1.messages.jsonl").read_text()
    if opponent == "nop":
        assert seat["cached_tokens"] == result["cached_tokens"] == 4
        assert seat["prompt_tokens"] == 20 and seat["completion_tokens"] == 10
        assert "scaffold" not in result["seats"]["2"]
    if opponent == "llm:test":
        assert result["seats"]["2"]["scaffold"] == "react"
        assert "prompt_hash" not in result["seats"]["2"]


def test_mock_skills_without_keys_or_pricing(spec, tmp_path, monkeypatch):
    from test_skills_runner import FakeGame

    monkeypatch.setattr(FakeGame, "recruit", lambda self, unit, count, player: {"count": count}, raising=False)
    monkeypatch.setattr(FakeGame, "find_sites", lambda self, **kwargs: [], raising=False)
    out = tmp_path / "mock"
    row = runner.run(spec, "public", "repl:mock-scripted", out, container_factory=StubContainer,
                     llm_options={"sandbox": "subprocess"})
    assert row["status"] == "finished" and row["cost"] == 0 and row["requests"] == 4
    assert runner.verify_dir(out, {spec["id"]: spec}) == [(row, [])]


def test_paid_repl_requires_explicit_budget(tmp_path):
    from eval import cpu_ladder

    players = ["repl:test", "nop"]
    prices = {"test": [0, 0]}
    with pytest.raises(ValueError, match="budget"):
        league.run_league(league.schedule(players, [1]), tmp_path, league.run_match, prices=prices)
    for cli, extra in ((league, []), (cpu_ladder, ["--run"])):
        with pytest.raises(ValueError, match="budget"):
            cli.main(["--players", *players, "--output", str(tmp_path), "--prices", json.dumps(prices), *extra])
        with pytest.raises(ValueError, match="pricing"):
            cli.main(["--players", *players, "--output", str(tmp_path), "--budget", "1", *extra])
    assert not (tmp_path / "results.jsonl").exists()
