"""eval.skills.practice: one notebook carried between public attempts, every request billed to one ledger."""
import hashlib
import json
import shutil
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from eval.league import BudgetMeter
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
        if isinstance(value, BaseException):
            raise value
        return value


def fake_run(calls, status="finished"):
    """Stands in for runner.run: writes the files practice reads back."""
    def run(spec, variant, policy, output, **kwargs):
        calls.append((variant, kwargs["notebook"], output.name))
        output.mkdir(parents=True)
        row = {"run": f"{spec['id']}.{variant}.llm-m", "status": status, "failure_class": "none" if status == "finished" else "technical",
               "score": 0.25, "value": 77, "passed": False, "challenge": spec["id"], "variant": variant, "policy": policy,
               "heldout": None, "notebook_sha256": P.digest(kwargs["notebook"]), "requests": 0}
        (output / f"{row['run']}.p1.messages.jsonl").write_text(json.dumps({"match_id": row["run"], "turn": 1, "round": 1, "tick": 0, "tool_calls": [
            {"id": "a", "function": {"name": "set_tax", "arguments": "{\"level\": 3}"}},
            {"id": "b", "function": {"name": "build", "arguments": "{}"}}], "tool_results": [
            {"tool_call_id": "a", "result": {"tax": 3, "round": "1/6"}}, {"tool_call_id": "b", "result": {"error": "no site"}}]}) + "\n")
        end = {"kind": "match_end", "tick": 6000, "outcome": {"winner": None}, "summary": {"1": SEAT, "2": SEAT}}
        refused = {"kind": "command", "player": 1, "ok": False, "tick": 200, "cmd": "recruit", "error": "no gold"}
        log = output / f"{row['run']}.jsonl"
        log.write_text("".join(json.dumps({**e, "nonce": len(calls)}) + "\n" for e in (refused, end)))
        row["episode_sha256"] = hashlib.sha256(log.read_bytes()).hexdigest()
        runner._append(output / "results.jsonl", row)
        if kwargs.get("prices"):  # charged as env.opponents does, under the same run name for every such attempt
            meter = BudgetMeter(kwargs["ledger"], kwargs["budget"], kwargs["prices"])
            held = meter.reserve("m", 100, 100, match_id=row["run"])
            meter.record_actual("m", 100, 10, cost=0.02, reserved_charge=held, match_id=row["run"])
        return row
    return run


@pytest.fixture
def spec():
    return load()["econ-1"]


def go(spec, out, client, calls, **kwargs):
    return P.practice(spec, "llm:m", out, client=client, budget=5, prices=PRICES,
                      run=fake_run(calls, kwargs.pop("status", "finished")), **kwargs)


def stop(spec, out, client, calls, **kwargs):
    """Play on until the process dies while the last attempt's notebook is being written."""
    client.replies.append(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        go(spec, out, client, calls, **kwargs)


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
    stop(spec, tmp_path, Client(), calls, attempts=2)
    assert go(spec, tmp_path, Client(reply("two"), reply("three")), calls, attempts=3) == "three"
    assert [c[2] for c in calls] == ["attempt-1", "attempt-2", "attempt-3"] and calls[2][1] == "two"


@pytest.mark.parametrize("replies, why", [
    ([reply(""), reply("cut", finish="length"), reply("")], "empty reply"),
    ([TimeoutError(), TimeoutError(), TimeoutError()], "TimeoutError")])
def test_failed_update_keeps_the_notebook_and_settles_each_request(spec, tmp_path, monkeypatch, replies, why):
    monkeypatch.setattr(P.ask, "__kwdefaults__", {"sleep": lambda s: None})
    assert go(spec, tmp_path, Client(reply("one"), *replies), [], attempts=2) == "one"
    note = json.loads((tmp_path / "notebook-2.json").read_text())
    assert note["update"] == why and note["changed"] is False
    assert len((tmp_path / "usage.jsonl").read_text().splitlines()) == 6  # two games, one update, three failed asks


def edit_row(directory, **change):
    row = json.loads((directory / "results.jsonl").read_text())
    (directory / "results.jsonl").write_text(json.dumps({**row, **change}) + "\n")


@pytest.mark.parametrize("change", [{"variant": "t1", "heldout": "f" * 64}, {"heldout": "f" * 64}, {"policy": "llm:other"},
                                    {"challenge": "econ-2"}, {"notebook_sha256": P.digest("other")},
                                    {"requests": 3}, {"run": "econ-1.t1.llm-m"}, {"episode_sha256": "0" * 64}])
def test_a_resumed_attempt_from_elsewhere_never_reaches_the_notebook(spec, tmp_path, change):
    stop(spec, tmp_path, Client(), [], attempts=1)
    edit_row(tmp_path / "attempt-1", **change)
    client = Client()
    with pytest.raises(runner.RunError, match="not from this practice|not the log|made elsewhere"):
        go(spec, tmp_path, client, [], attempts=1)
    assert client.sent == []


def test_a_broken_notebook_chain_is_refused(spec, tmp_path):
    go(spec, tmp_path, Client(reply("one"), reply("two")), [], attempts=2)
    with pytest.raises(runner.RunError, match="challenge"):
        go(load()["econ-2"], tmp_path, Client(), [], attempts=2)
    with pytest.raises(runner.RunError, match="policy"):
        P.practice(spec, "llm:n", tmp_path, budget=5, prices={"n": [1, 2]}, run=fake_run([]), attempts=2)
    first, second = tmp_path / "notebook-1.json", tmp_path / "notebook-2.json"
    kept = first.read_text()
    first.write_text(json.dumps({**json.loads(kept), "notebook": "edited", "sha256": P.digest("edited")}))
    with pytest.raises(runner.RunError, match="notebook-1.json is not in"):
        go(spec, tmp_path, Client(), [], attempts=2)
    first.unlink()
    with pytest.raises(runner.RunError, match="later notebook exists"):
        go(spec, tmp_path, Client(), [], attempts=2)
    assert second.exists() and (tmp_path / "notebook-2.txt").read_text() == "two"


def test_lost_or_colliding_ledgers_and_a_second_process_are_refused(spec, tmp_path):
    out = tmp_path / "out"
    go(spec, out, Client(reply("one")), [], attempts=1)
    lines = (out / "spend.jsonl").read_text().splitlines(keepends=True)
    (out / "spend.jsonl").write_text("".join(lines[:-1]))
    with pytest.raises(runner.RunError, match="does not hold the spend"):
        go(spec, out, Client(), [], attempts=2)
    with pytest.raises(runner.RunError, match="must be its spend.jsonl"):
        go(spec, out, Client(), [], ledger=out / "notebook-1.json.tmp")
    with pytest.raises(runner.RunError, match="must be its spend.jsonl"):
        runner.run(spec, "public", "scripted:positive", out, ledger=out / ".econ-1.public.scripted-positive.lock")
    with (out / ".practice.lock").open("w") as lock:
        P.fcntl.flock(lock, P.fcntl.LOCK_EX)
        with pytest.raises(runner.RunError, match="another process"):
            go(spec, out, Client(), [])


def test_a_ledger_of_the_same_length_is_not_the_same_ledger(spec, tmp_path):
    out = tmp_path / "out"
    stop(spec, out, Client(reply("one")), [], attempts=2)
    kept = (out / "spend.jsonl").read_text()
    (out / "spend.jsonl").write_text(kept.replace("0", "1", 1))
    with pytest.raises(runner.RunError, match="does not hold the spend"):
        go(spec, out, Client(), [], attempts=2)
    (out / "spend.jsonl").write_text(kept + kept)  # only ever longer when others share it
    assert go(spec, out, Client(reply("two")), [], attempts=2) == "two"


def test_turns_of_another_run_or_a_half_played_attempt_are_refused(spec, tmp_path):
    stop(spec, tmp_path, Client(), [], attempts=1)
    transcript = tmp_path / "attempt-1" / "econ-1.public.llm-m.p1.messages.jsonl"
    transcript.write_text(json.dumps({"match_id": "econ-1.t1.llm-m", "turn": 1}) + "\n" + transcript.read_text())
    client = Client()
    with pytest.raises(runner.RunError, match="turns of another run"):
        go(spec, tmp_path, client, [], attempts=1)
    (tmp_path / "attempt-1" / "results.jsonl").unlink()
    with pytest.raises(runner.RunError, match="never finished"):
        go(spec, tmp_path, client, [], attempts=1)
    assert client.sent == []


def test_checkpoints_without_their_mark_or_from_another_ledger_are_refused(spec, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    stop(spec, a, Client(reply("one"), reply("two")), [], attempts=3)  # attempts 1 and 3 share a run name
    stop(spec, b, Client(reply("one"), reply("two")), [None], attempts=3)
    kept = (a / "attempt-3").rename(tmp_path / "kept")
    (b / "attempt-3").rename(a / "attempt-3")
    with pytest.raises(runner.RunError, match="made elsewhere"):
        go(spec, a, Client(), [], attempts=3)
    (a / "attempt-3").rename(b / "attempt-3")
    kept.rename(a / "attempt-3")
    for name in ("attempt-2", "notebook-2.json"):  # a finished attempt together with its own notebook
        (a / name).rename(tmp_path / name)
        shutil.copytree(b / name, a / name) if (b / name).is_dir() else shutil.copy(b / name, a / name)
    with pytest.raises(runner.RunError, match="made elsewhere"):
        go(spec, a, Client(), [], attempts=3)
    for name in ("attempt-2", "notebook-2.json"):
        (a / name).rename(tmp_path / f"b-{name}")
        (tmp_path / name).rename(a / name)
    (a / "practice.json").rename(tmp_path / "mark")
    with pytest.raises(runner.RunError, match="made elsewhere"):
        go(spec, a, Client(), [], ledger=tmp_path / "fresh.jsonl")
    (tmp_path / "mark").rename(a / "practice.json")
    assert go(spec, a, Client(reply("three")), [], attempts=3) == "three"
    spend, usage = ([json.loads(line) for line in (a / name).read_text().splitlines()] for name in ("spend.jsonl", "usage.jsonl"))
    cut_off = sum(Decimal(row["charge"]) for row in usage if row.get("cost_basis") == "uncertain")  # keeps its reservation
    assert cut_off > 0 and sum(Decimal(row["charge"]) for row in spend) == Decimal("0.09") + cut_off  # 3 games, 3 updates


def test_the_transcript_of_another_attempt_under_the_same_run_name_is_refused(spec, tmp_path):
    stop(spec, tmp_path, Client(reply("one"), reply("two")), [], attempts=3)
    name = "econ-1.public.llm-m.p1.messages.jsonl"
    first, third = tmp_path / "attempt-1" / name, tmp_path / "attempt-3" / name
    first.write_text(first.read_text().replace("no site", "no wood"))
    third.write_bytes(first.read_bytes())
    with pytest.raises(runner.RunError, match="made elsewhere"):  # the finished attempt 1 was changed
        go(spec, tmp_path, Client(), [], attempts=3)
    first.write_text(first.read_text().replace("no wood", "no site"))
    client = Client()
    with pytest.raises(runner.RunError, match="attempt-3.*made elsewhere"):
        go(spec, tmp_path, client, [], attempts=3)
    assert client.sent == []


def test_a_notebook_from_another_practice_of_the_same_skill_is_refused(spec, tmp_path):
    go(spec, tmp_path / "a", Client(reply("one")), [], attempts=1)
    stop(spec, tmp_path / "b", Client(), [None], attempts=1)
    (tmp_path / "b" / "notebook-1.json").write_bytes((tmp_path / "a" / "notebook-1.json").read_bytes())
    with pytest.raises(runner.RunError, match="made elsewhere"):
        go(spec, tmp_path / "b", Client(), [], attempts=2)


def test_a_changed_text_copy_is_restored_from_its_record(spec, tmp_path):
    go(spec, tmp_path, Client(reply("one")), [], attempts=1)
    (tmp_path / "notebook-1.txt").write_text("from another practice")
    go(spec, tmp_path, Client(), [], attempts=1)
    assert (tmp_path / "notebook-1.txt").read_text() == "one"


def test_attempt_without_a_result_asks_nothing(spec, tmp_path):
    client = Client()
    assert go(spec, tmp_path, client, [], attempts=2, status="error") == ""
    assert client.sent == [] and "skipped" in json.loads((tmp_path / "notebook-1.json").read_text())["update"]


def test_the_model_shortens_a_long_notebook_itself(spec, tmp_path):
    client = Client(reply("x" * 5000), reply("short"))
    assert go(spec, tmp_path, client, [], attempts=1) == "short"
    note = json.loads((tmp_path / "notebook-1.json").read_text())
    assert (note["too_long"], note["shortened"], note["cut"], note["update"]) == (5000, "ok", 0, "ok")
    first, second = (sent["messages"] for sent in client.sent)
    assert second[:len(first)] == first and second[-2]["content"] == "x" * 5000 and "5000 characters" in second[-1]["content"]
    spend, used = (P.read_log(tmp_path / name) for name in ("spend.jsonl", "usage.jsonl"))
    held = [row for row in spend if row["match_id"].endswith(".notebook-1") and "kind" not in row]
    settled = [row["charge"] for row in used if row["match_id"].endswith(".notebook-1")]
    assert len(held) == 2 and settled == ["0.01", "0.01"]  # each request is reserved and settled on its own
    assert sum(Decimal(row["charge"]) for row in spend) == Decimal("0.04")  # and 0.02 for the game


@pytest.mark.parametrize("second, why", [(reply("line\n" * 1000), "ok"), (reply(""), "empty reply"), (TimeoutError(), "TimeoutError")])
def test_a_notebook_that_stays_too_long_is_asked_about_once_then_loses_whole_lines(spec, tmp_path, second, why):
    client = Client(reply("line\n" * 1000), second)
    notebook = go(spec, tmp_path, client, [], attempts=1)
    assert notebook == ("line\n" * 800).rstrip() and len(client.sent) == 2
    note = json.loads((tmp_path / "notebook-1.json").read_text())
    assert (note["cut"], note["shortened"], note["update"]) == (1000 * 5 - 1 - len(notebook), why, "ok")


def test_a_paid_notebook_survives_a_budget_that_ends_before_it_is_shortened(spec, tmp_path):
    client = Client(reply("line\n" * 1000, cost=4.97))
    notebook = go(spec, tmp_path, client, [], attempts=1)
    assert notebook == ("line\n" * 800).rstrip() and len(client.sent) == 1
    assert json.loads((tmp_path / "notebook-1.json").read_text())["shortened"] == "budget spent"
    again = Client()
    assert go(spec, tmp_path, again, [], attempts=1) == notebook and again.sent == []


def test_other_ledger_errors_while_shortening_are_not_swallowed(spec, tmp_path, monkeypatch):
    real, seen = BudgetMeter.reserve, []

    def reserve(self, *args, **context):
        seen.append(context["match_id"])
        if sum(run.endswith(".notebook-1") for run in seen) == 2:
            raise ValueError("ledger is broken")
        return real(self, *args, **context)
    monkeypatch.setattr(BudgetMeter, "reserve", reserve)
    with pytest.raises(ValueError, match="ledger is broken"):
        go(spec, tmp_path, Client(reply("x" * 5000)), [], attempts=1)


@pytest.mark.parametrize("text, kept", [
    ("a" * 4000, 4000), ("a" * 4000 + "\nb", 4000), ("a" * 4001, 4000),
    ("a" * 2000 + "\n" + "b" * 3000, 2000), ("a" * 1999 + "\n" + "b" * 3000, 4000), ("a\nb", 3)])
def test_fit_cuts_after_a_whole_line_unless_that_leaves_under_half(text, kept):
    assert P.fit(text) == text[:kept]


def test_the_writer_is_told_whose_numbers_are_whose(spec):
    end = {"kind": "match_end", "tick": 6000, "outcome": {"winner": 1}, "summary": {"1": {**SEAT, "lord_hp": 150000}, "2": {**SEAT, "lord_hp": 0}}}
    text = P.update_messages(spec, "", {"score": 1.0}, "", [end])[1]["content"]
    result = json.loads(next(line for line in text.splitlines() if line.startswith('{"')))
    assert (result["end_of_match"]["agent"]["lord_hp"], result["end_of_match"]["opponent"]["lord_hp"]) == (150000, 0)
    assert "agent is you" in text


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
    from env.opponents import default_system_prompt
    plain = runner.brief_prompt(spec)
    assert plain == default_system_prompt(1) + "\n\nSkills challenge econ-1: " + spec["brief"]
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
