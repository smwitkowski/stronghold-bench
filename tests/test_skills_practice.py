"""eval.skills.practice: one notebook carried between public attempts, every request billed to one ledger."""
import json
from types import SimpleNamespace as NS

import pytest

from eval.skills import load, practice as P, runner

PRICES = {"m": [1, 2, 0.1]}
SEAT = {"lord_hp": 1, "lord_max_hp": 1, "army_gold": 0, "siege_gold": 0, "kill_points": 0, "fort_gold": 0,
        "fort_damage_taken": 0, "enclosed": False, "was_enclosed": False, "gold": 5, "stock_sell_gold": 0, "tax_net": 77,
        "food_delivered": 0, "population": 3, "popularity": 60.0}


def reply(text, finish="stop", cost=0.01):
    return NS(id="g", usage=NS(prompt_tokens=100, completion_tokens=10, cost=cost, model_extra={}),
              choices=[NS(finish_reason=finish, message=NS(content=text))])


class Client:
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kwargs):
        self.sent.append(kwargs)
        value = self.replies.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


def fake_run(calls, status="finished"):
    """Stands in for runner.run: writes the files practice reads back."""
    def run(spec, variant, policy, output, **kwargs):
        calls.append((variant, kwargs["notebook"], output.name))
        output.mkdir(parents=True)
        row = {"run": f"{spec['id']}.{variant}.llm-m", "status": status, "failure_class": "none" if status == "finished" else "technical",
               "score": 0.25, "value": 77, "passed": False}
        (output / f"{row['run']}.p1.messages.jsonl").write_text(json.dumps({"turn": 1, "round": 1, "tick": 0, "tool_calls": [
            {"id": "a", "function": {"name": "set_tax", "arguments": "{\"level\": 3}"}},
            {"id": "b", "function": {"name": "build", "arguments": "{}"}}], "tool_results": [
            {"tool_call_id": "a", "result": {"tax": 3, "round": "1/6"}}, {"tool_call_id": "b", "result": {"error": "no site"}}]}) + "\n")
        end = {"kind": "match_end", "tick": 6000, "outcome": {"winner": None}, "summary": {"1": SEAT, "2": SEAT}}
        refused = {"kind": "command", "player": 1, "ok": False, "tick": 200, "cmd": "recruit", "error": "no gold"}
        (output / f"{row['run']}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (refused, end)))
        runner._append(output / "results.jsonl", row)
        return row
    return run


@pytest.fixture
def spec():
    return load()["econ-1"]


def go(spec, out, client, calls, **kwargs):
    return P.practice(spec, "llm:m", out, client=client, budget=5, prices=PRICES,
                      run=fake_run(calls, kwargs.pop("status", "finished")), **kwargs)


def test_only_the_notebook_moves_between_attempts_and_public_variants_alternate(spec, tmp_path):
    calls, client = [], Client(reply("one"), reply("two"), reply("three"))
    assert go(spec, tmp_path, client, calls, attempts=3) == "three"
    assert calls == [("public", "", "attempt-1"), ("p2", "one", "attempt-2"), ("public", "two", "attempt-3")]
    prompt = client.sent[1]["messages"][1]["content"]
    for part in ("Your notebook before this attempt:\none", '"score": 0.25', "tick 200: recruit: no gold",
                 'set_tax {"level": 3} -> {"tax": 3}', "build {} -> ERROR no site"):
        assert part in prompt
    assert not any(v in prompt for v in ("heldout", "t1", "t2"))
    assert sum(json.loads(line)["charge"] == "0.01" for line in (tmp_path / "usage.jsonl").read_text().splitlines()) == 3


def test_rerun_continues_after_the_last_notebook(spec, tmp_path):
    calls = []
    go(spec, tmp_path, Client(reply("one")), calls, attempts=1)
    fake_run([])(spec, "p2", "llm:m", tmp_path / "attempt-2", notebook="one")  # played, but stopped before its update
    assert go(spec, tmp_path, Client(reply("two"), reply("three")), calls, attempts=3) == "three"
    assert [c[2] for c in calls] == ["attempt-1", "attempt-3"] and calls[1][1] == "two"


@pytest.mark.parametrize("replies, why", [
    ([reply(""), reply("cut", finish="length"), reply("")], "empty reply"),
    ([TimeoutError(), TimeoutError(), TimeoutError()], "TimeoutError")])
def test_failed_update_keeps_the_notebook_and_settles_each_request(spec, tmp_path, monkeypatch, replies, why):
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    monkeypatch.setattr(P.ask, "__kwdefaults__", {"sleep": lambda s: None})
    assert go(spec, tmp_path, Client(reply("one"), *replies), [], attempts=2) == "one"
    note = json.loads((tmp_path / "notebook-2.json").read_text())
    assert note["update"] == why and note["changed"] is False
    assert len((tmp_path / "usage.jsonl").read_text().splitlines()) == 4


def test_attempt_without_a_result_asks_nothing(spec, tmp_path):
    client = Client()
    assert go(spec, tmp_path, client, [], attempts=2, status="error") == ""
    assert client.sent == [] and "skipped" in json.loads((tmp_path / "notebook-1.json").read_text())["update"]


def test_long_notebook_is_cut_and_recorded(spec, tmp_path):
    assert len(go(spec, tmp_path, Client(reply("x" * 5000)), [], attempts=1)) == P.NOTEBOOK_CHARS
    assert json.loads((tmp_path / "notebook-1.json").read_text())["cut"] == 1000


def test_budget_stops_before_the_request(spec, tmp_path):
    client = Client(reply("one"))
    with pytest.raises(ValueError, match="budget exceeded"):
        P.practice(spec, "llm:m", tmp_path, client=client, budget=0.001, prices=PRICES, attempts=1, run=fake_run([]))
    assert client.sent == []


def test_practice_and_notebooks_are_for_paid_llm_policies(spec, tmp_path):
    with pytest.raises(runner.RunError, match="only llm"):
        P.practice(spec, "scripted:positive", tmp_path, budget=1, prices=PRICES)
    with pytest.raises(runner.RunError, match="budget and prices"):
        P.practice(spec, "llm:m", tmp_path)
    with pytest.raises(runner.RunError, match="only llm"):
        runner.run(spec, "public", "scripted:positive", tmp_path, notebook="x")


def test_notebook_goes_into_the_prompt_and_absence_changes_nothing(spec):
    plain = runner.brief_prompt(spec)
    assert runner.brief_prompt(spec, notebook="tax low") == plain + "\n\nYour notebook, written after earlier attempts:\ntax low"
    assert runner.brief_prompt(spec, notebook="").endswith("(empty)")
    assert runner.brief_prompt(spec, notebook=None) == plain


def test_long_record_keeps_the_start_and_the_end(tmp_path):
    rows = [{"turn": n, "tick": n, "tool_calls": [{"id": "a", "function": {"name": f"cmd{n}", "arguments": "{}"}}],
             "tool_results": [{"tool_call_id": "a", "result": {"text": "y" * 500}}]} for n in range(200)]
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    text = P.attempt_record(path, limit=4000)
    assert "cmd0 " in text and "cmd199 " in text and "left out" in text and len(text) < 4200
