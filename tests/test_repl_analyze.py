from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace as Obj

import pytest

from eval.repl_analyze import Dataset, main
from repl.sandbox import IMAGE, Sandbox

FIXTURE = Path(__file__).parent / "fixtures" / "repl"


@pytest.fixture
def workers(monkeypatch):
    processes = []
    start = Sandbox.__init__

    def track(self, backend):
        start(self, backend)
        processes.append(self.process)

    monkeypatch.setattr(Sandbox, "__init__", track)
    yield
    assert processes and all(p.poll() is not None and p.stdin.closed and p.stdout.closed for p in processes)


def test_tools():
    data = Dataset(FIXTURE)
    assert [r["run"] for r in data.list_runs("campaign", "fort", "llm:toy/red", "timeout")] == ["run-1"]
    assert not data.list_runs(model="missing")
    assert len(data.load_run("run-1")["orders"]) == 2
    assert len(data.grep_orders("^bui.d$", limit=1)) == 1
    assert len(data.grep_orders("run-2", "run")) == 1
    assert data.grep_refusals("afford")[0]["count"] == 2
    assert data.grep_refusals("build")[0]["example"]["slice"] == 1
    assert data.slice_summary("run-1", 1, 2)[0]["execution_refused"] == 1
    assert data.slice_summary("run-2")[0]["unknown"] == 1
    assert data.slice_summary("run-2")[1]["accepted_delta"] == -1
    stats = data.cohort_stats()
    assert stats["rates"]["timeout"] == 0.5
    assert stats["refusals"] == {"submission": {"cannot afford": 2}, "execution": {"failed in game": 1}}


@pytest.mark.parametrize("name", ["../matches.jsonl", "/etc/passwd", "log.key", "x.messages.jsonl", "LOG.KEY"])
def test_no_file_arguments(name):
    data = Dataset(FIXTURE)
    for tool in (data.load_run, data.slice_summary, data._open):
        with pytest.raises(ValueError):
            tool(name)
    with pytest.raises(ValueError):
        data.grep_orders("", field=name)


@pytest.mark.parametrize("name", ["matches.jsonl", "orders.jsonl"])
def test_link_escape(tmp_path, name):
    root = shutil.copytree(FIXTURE, tmp_path / "input")
    (root / name).unlink()
    (root / name).symlink_to(FIXTURE / name)
    with pytest.raises(ValueError, match="safely"):
        Dataset(root)


def test_private_field_not_echoed(tmp_path):
    root = shutil.copytree(FIXTURE, tmp_path / "input")
    orders = root / "orders.jsonl"
    lines = orders.read_text().splitlines(keepends=True)
    row = json.loads(lines[0])
    row["args"]["private-sentinel"] = "private-sentinel"
    orders.write_text("".join([json.dumps(row) + "\n", *lines[1:]]))
    with pytest.raises(ValueError, match="invalid public row") as exc:
        Dataset(root)
    assert "private-sentinel" not in str(exc.value)


def arguments(out, task="diagnostics", directory=FIXTURE):
    return ["--input", str(directory), "--output", str(out), "--task", task, "--model", "parent",
            "--sub-model", "sub", "--budget", "1", "--prices", '{"parent":[1,2],"sub":[2,3]}',
            "--sandbox", "subprocess", "--max-turns", "2"]


@pytest.mark.parametrize("flag", ["--budget", "--prices"])
def test_required(tmp_path, flag):
    args = arguments(tmp_path / "out.json")
    i = args.index(flag)
    with pytest.raises(SystemExit):
        main(args[:i] + args[i+2:], client=Obj(trusted_offline_mock=True))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("missing", ["sub", "parent"])
def test_prices_cover_both(tmp_path, missing):
    args = arguments(tmp_path / "out.json")
    args[args.index("--prices")+1] = json.dumps({missing: [1, 2]})
    with pytest.raises(SystemExit):
        main(args, client=Obj(trusted_offline_mock=True))


def test_prior_spend_stops_dispatch(workers, tmp_path):
    ledger = tmp_path / "spend.jsonl"
    ledger.write_text('{"charge":"1"}\n')
    with pytest.raises(ValueError, match="budget exceeded"):
        main(arguments(tmp_path / "out.json"), client=Obj(trusted_offline_mock=True))
    assert ledger.read_text() == '{"charge":"1"}\n'


COMMON = """
runs = list_runs()
stats = cohort_stats()
timeouts = [r['run'] for r in runs if r['status']=='timeout']
assert llm_query('private-sentinel') == 'ok'
print(len(runs), stats['accepted'], len(timeouts))
"""
SCRIPTS = {
    "diagnostics": """
report = dict(summary="Wall time limits", dataset_scope=dict(runs_scanned=len(runs),
    tracks=sorted(stats['counts']['track']), limits=['Observational only']),
    findings=[dict(title="Timeouts", claim="Runs reached the wall limit", count=len(timeouts),
    denominator=len(runs), evidence_runs=ids, example_slices=[], caveat="No game outcome inferred")])
""",
    "playbook": """
report = dict(target_track="mixed", summary="Time management", skills=[dict(name="Clock",
    when_to_apply="During bounded matches", rule="Monitor elapsed time", anti_pattern="Ignore the clock",
    supporting_runs=ids, confidence_note="Timeouts observed, intervention untested")])
"""
}


class Scripted:
    trusted_offline_mock = True

    def __init__(self, task, absent="run-999999"):
        self.absent = absent
        self.chat = Obj(completions=self)
        self.task = task
        self.rounds = 0

    def create(self, *, model, messages, tools, **kwargs):
        if model == "sub":
            assert tools is None
            message = Obj(content="ok")
        else:
            assert tools[0]["function"]["name"] == "run_python"
            self.rounds += 1
            if self.rounds == 1:
                code = COMMON + f"ids = [{self.absent!r}]\n" + SCRIPTS[self.task] + "\nFINAL(report)"
            else:
                output = messages[-1]["content"]
                assert "unknown run_id" in output
                assert "private-sentinel" not in output
                self.numbers = list(map(int, output.splitlines()[0].split()))
                code = "ids[:] = timeouts[:3]\nFINAL(report)"
            function = Obj(name="run_python", arguments=json.dumps({"code": code}))
            message = Obj(content=None, tool_calls=[Obj(id=str(self.rounds), function=function)])
        return Obj(choices=[Obj(message=message)], usage=Obj(prompt_tokens=10, completion_tokens=5))


def exercise(directory, out, task, docker=False):
    args = arguments(out, task, directory)
    if docker:
        i = args.index("--sandbox")
        del args[i:i+2]
    client = Scripted(task)
    main(args, client=client)
    assert client.rounds == 2
    assert "private-sentinel" in out.with_suffix(".messages.jsonl").read_text()
    assert "private-sentinel" not in out.read_text()
    rows = (out.parent / "usage.jsonl").read_text().splitlines()
    assert [json.loads(line)["model"] for line in rows[-3:]] == ["parent", "sub", "parent"]
    report = json.loads(out.read_text())
    return client.numbers, report


@pytest.mark.parametrize("task", list(SCRIPTS))
def test_submission_retry(workers, tmp_path, task):
    numbers, report = exercise(FIXTURE, tmp_path / "report.json", task)
    assert numbers == [2, 3, 1]
    if task == "diagnostics":
        assert report["findings"][0]["evidence_runs"] == ["run-1"]
    else:
        assert report["skills"][0]["supporting_runs"] == ["run-1"]


def test_docker(request, tmp_path):
    if not shutil.which("docker") or subprocess.run(
            ["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
        pytest.skip("local Docker REPL image unavailable")
    # Activate cleanup tracking only once a worker will start, so a skip has no teardown to fail.
    request.getfixturevalue("workers")
    assert exercise(FIXTURE, tmp_path / "out.json", "diagnostics", docker=True)[0] == [2, 3, 1]


@pytest.mark.skipif(not os.getenv("STRONGHOLD_V1_DATASET"), reason="optional private dataset")
def test_private_dataset(tmp_path):
    directory = Path(os.environ["STRONGHOLD_V1_DATASET"])
    dest = Path(os.environ.get("STRONGHOLD_ANALYSIS_OUTPUT", tmp_path))
    for task in SCRIPTS:
        numbers, report = exercise(directory, dest / f"{task}.json", task)
        print(task, "runs, accepted, timeouts:", numbers)
        assert numbers[0] == len((directory / "matches.jsonl").read_text().splitlines())
        assert numbers[1] == len((directory / "orders.jsonl").read_text().splitlines())


def test_turn_limit_keeps_ledger_without_report(workers, tmp_path):
    out = tmp_path / "report.json"
    args = arguments(out)
    args[-1] = "1"
    with pytest.raises(RuntimeError, match="max turns"):
        main(args, client=Scripted("diagnostics"))
    assert not out.exists()
    assert (tmp_path / "spend.jsonl").stat().st_size > 0
    assert (tmp_path / "report.messages.jsonl").stat().st_mode & 0o077 == 0


def test_replaced_input_directory(tmp_path):
    root = shutil.copytree(FIXTURE, tmp_path / "input")
    data = Dataset(root)
    before = data.load_run("run-1")
    root.rename(tmp_path / "original")
    swapped = shutil.copytree(FIXTURE, tmp_path / "swapped")
    (swapped / "orders.jsonl").write_text((swapped / "orders.jsonl").read_text().splitlines(keepends=True)[0])
    root.symlink_to(swapped)
    # Queries never reopen the input, so a swapped directory is never read.
    assert data.load_run("run-1") == before


class Parent:
    trusted_offline_mock = True

    def __init__(self, result):
        self.chat = Obj(completions=self)
        self.result = result
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Rejected(Exception):
    status_code = 429


@pytest.mark.parametrize("result, error, basis, cost", [
    (Obj(choices=[Obj(message=Obj())]), RuntimeError, "uncertain", None),
    (TimeoutError(), TimeoutError, "uncertain", None),
    (Rejected(), Rejected, "rejected", None),
    (Obj(choices=[Obj(message=Obj())], usage=Obj(cost="0.004")), RuntimeError, None, "0.004"),
])
def test_parent_settlement(tmp_path, workers, result, error, basis, cost):
    args = arguments(tmp_path / "report.json")
    args[-1] = "1"
    with pytest.raises(error):
        main(args, client=Parent(result))
    spend = [json.loads(line) for line in (tmp_path / "spend.jsonl").read_text().splitlines()]
    usage = json.loads((tmp_path / "usage.jsonl").read_text())
    reserved = Decimal(spend[0]["input_tokens"] + 2 * 16384) / 1_000_000
    expected = reserved if basis == "uncertain" else Decimal(cost or 0)
    assert Decimal(spend[0]["charge"]) == reserved
    assert sum(Decimal(row["charge"]) for row in spend) == Decimal(usage["charge"]) == expected
    assert usage.get("cost_basis") == basis
    if cost is None:
        assert "provider_cost" not in usage
    else:
        assert usage["provider_cost"] == cost


def test_fatal_settlement(tmp_path, workers, monkeypatch):
    from eval import league

    append = league._append_line

    def fail_usage(stream, line):
        if Path(stream.name).name == "usage.jsonl":
            raise OSError("ledger write failed")
        append(stream, line)

    monkeypatch.setattr(league, "_append_line", fail_usage)
    client = Scripted("diagnostics")
    out = tmp_path / "report.json"
    with pytest.raises(OSError, match="ledger write failed"):
        main(arguments(out), client=client)
    assert client.rounds == 1 and not out.exists()
    assert not out.with_suffix(".messages.jsonl").read_text()


@pytest.mark.parametrize("choices", [[], [Obj()], [Obj(message=None)]])
def test_missing_message(tmp_path, choices):
    with pytest.raises(ValueError, match="no choice message"):
        main(arguments(tmp_path / "report.json"), client=Parent(Obj(choices=choices)))
    assert json.loads((tmp_path / "usage.jsonl").read_text())["cost_basis"] == "uncertain"


@pytest.mark.parametrize("call", [Obj(), Obj(id="1", function=Obj(name="run_python", arguments="[" * 5000))])
def test_malformed_call_uses_turn(tmp_path, call):
    client = Parent(Obj(choices=[Obj(message=Obj(tool_calls=[call]))]))
    with pytest.raises(RuntimeError, match="max turns"):
        main(arguments(tmp_path / "report.json"), client=client)
    assert client.calls == 2


@pytest.mark.parametrize("pattern", ["[", "(?=build)", r"(b)\1", "x" * 1025])
def test_invalid_search(pattern):
    data = Dataset(FIXTURE)
    for search in (data.grep_orders, data.grep_refusals):
        with pytest.raises(ValueError, match="regex"):
            search(pattern)


def write_tables(root, matches, orders):
    root.mkdir()
    for name, rows in (("matches", matches), ("orders", orders)):
        (root / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


@pytest.fixture
def tables():
    return [[json.loads(line) for line in (FIXTURE / f"{name}.jsonl").read_text().splitlines()]
            for name in ("matches", "orders")]


@pytest.mark.parametrize("case", ["truncated", "wrong seat", "duplicate"])
def test_inconsistent_orders(tmp_path, tables, case):
    matches, orders = tables
    if case == "truncated":
        orders.pop()
    elif case == "wrong seat":
        orders[0]["player"] = 2
    else:
        orders[1]["seq"] = orders[0]["seq"]
    root = tmp_path / "data"
    write_tables(root, matches, orders)
    with pytest.raises(ValueError, match="duplicate" if case == "duplicate" else "counts differ"):
        Dataset(root)


def test_model_order_and_deduplication(tmp_path, tables):
    matches, orders = tables
    for i, (p1, p2) in enumerate([("red", "blue"), ("blue", "blue")]):
        match_id = f"llm%3Atoy%2F{p1}-vs-llm%3Atoy%2F{p2}-s7"
        matches[i].update(track="arena", p1=f"llm:toy/{p1}", p2=f"llm:toy/{p2}", match_id=match_id)
        for order in orders:
            if order["run"] == matches[i]["run"]:
                order["match_id"] = match_id
    root = tmp_path / "data"
    write_tables(root, matches, orders)
    models = Dataset(root).cohort_stats()["counts"]["model"]
    assert list(models.items()) == [("llm:toy/red", 1), ("llm:toy/blue", 2)]


def test_unfinished_slice_counts_toward_limit(tmp_path, tables):
    matches, orders = tables
    matches[0]["slices"] = 10000
    orders[1]["slice"] = 10000
    root = tmp_path / "data"
    write_tables(root, matches, orders)
    data = Dataset(root)
    with pytest.raises(ValueError, match="10000"):
        data.slice_summary("run-1")
    assert len(data.slice_summary("run-1", end=10000)) == 10000


def test_disjoint_session_citations(tmp_path, tables):
    matches, orders = tables
    for known, absent in [("run-1", "run-3"), ("run-3", "run-1")]:
        root = tmp_path / known
        write_tables(root, [dict(matches[0], run=known)], [dict(o, run=known) for o in orders[:2]])
        out = tmp_path / f"{known}.json"
        main(arguments(out, directory=root), client=Scripted("diagnostics", absent))
        assert json.loads(out.read_text())["findings"][0]["evidence_runs"] == [known]


@pytest.mark.parametrize("client", [None, object()])
def test_live_subprocess_rejected(tmp_path, capsys, client):
    with pytest.raises(SystemExit):
        main(arguments(tmp_path / "report.json"), client=client)
    assert "requires Docker" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_exclusive_report_before_dispatch(tmp_path, capsys, monkeypatch):
    out = tmp_path / "report.json"
    args = arguments(out)
    owner = Scripted("diagnostics")
    create = owner.create

    def overlapping_request(**kwargs):
        assert not out.exists()
        if not owner.rounds:
            contender = Parent(AssertionError("second dispatch"))
            with pytest.raises(SystemExit):
                main(args, client=contender)
            assert "already in progress" in capsys.readouterr().err
            assert contender.calls == 0
        return create(**kwargs)

    monkeypatch.setattr(owner, "create", overlapping_request)
    main(args, client=owner)
    assert json.loads(out.read_text())["summary"] == "Wall time limits"
    assert len(out.with_suffix(".messages.jsonl").read_text().splitlines()) == 3
    assert len((tmp_path / "usage.jsonl").read_text().splitlines()) == 3


def test_publication_preserves_competing_file(tmp_path, monkeypatch):
    out = tmp_path / "report.json"
    link = os.link

    def publish(src, dest):
        assert json.loads(Path(src).read_text())["summary"] == "Wall time limits"
        out.write_text("other report")
        link(src, dest)

    monkeypatch.setattr(os, "link", publish)
    with pytest.raises(FileExistsError):
        main(arguments(out), client=Scripted("diagnostics"))
    assert out.read_text() == "other report"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "report.json", "report.messages.jsonl", "spend.jsonl", "usage.jsonl"]


@pytest.mark.parametrize("change", ["duplicate", "truncate"])
def test_queries_use_validated_orders_snapshot(tmp_path, change):
    shutil.copytree(FIXTURE, tmp_path / "data")
    orders = tmp_path / "data" / "orders.jsonl"
    data = Dataset(tmp_path / "data")
    before = data.load_run("run-1"), data.grep_orders(".*"), data.cohort_stats()
    lines = orders.read_text().splitlines(keepends=True)
    orders.write_text("".join(lines + lines[:1] if change == "duplicate" else lines[:-1]))
    assert (data.load_run("run-1"), data.grep_orders(".*"), data.cohort_stats()) == before


class Explorer:
    """Never calls FINAL; records each tool output and the opening prompt."""
    trusted_offline_mock = True

    def __init__(self):
        self.chat = Obj(completions=self)
        self.seen = []

    def create(self, *, model, messages, tools, **kwargs):
        self.seen.append(messages[-1]["content"])
        function = Obj(name="run_python", arguments=json.dumps({"code": "print(1)"}))
        message = Obj(content=None, tool_calls=[Obj(id=str(len(self.seen)), function=function)])
        return Obj(choices=[Obj(message=message)], usage=Obj(prompt_tokens=1, completion_tokens=1))


def test_turn_budget_is_announced_and_reminded(workers, tmp_path):
    args = arguments(tmp_path / "report.json")
    args[-1] = "5"
    client = Explorer()
    with pytest.raises(RuntimeError, match="max turns"):
        main(args, client=client)
    assert "You have 5 rounds in all" in client.seen[0]
    outputs = client.seen[1:]
    assert outputs[0] == "1\n"
    assert outputs[1:] == [f"1\n\n[{n} round(s) left: call FINAL(payload) now with what you have.]" for n in (3, 2, 1)]


def test_output_cap_and_rejected_rounds_are_traced(workers, tmp_path):
    out = tmp_path / "report.json"
    args = arguments(out) + ["--max-output-tokens", "777"]
    sent = []

    class Rejecting(Parent):
        def create(self, **kwargs):
            sent.append(kwargs["max_completion_tokens"])
            call = Obj(id="1", function=Obj(name="run_python", arguments='{"code": "x", "extra": 1}'))
            calls = [call] if len(sent) == 1 else [call, call]
            return Obj(choices=[Obj(message=Obj(content="thinking", tool_calls=calls))])

    with pytest.raises(RuntimeError, match="max turns"):
        main(args, client=Rejecting(None))
    assert sent == [777, 777]
    spend = [json.loads(line) for line in (tmp_path / "spend.jsonl").read_text().splitlines()]
    reservations = [row for row in spend if Decimal(row["charge"]) > 0]
    assert len(reservations) == 2
    assert all(Decimal(row["charge"]) == Decimal(row["input_tokens"] + 2 * 777) / 1_000_000 for row in reservations)
    rows = [json.loads(line) for line in (tmp_path / "report.messages.jsonl").read_text().splitlines()]
    assert rows == [
        {"rejected": 'arguments are not {"code": str}', "arguments": '{"code": "x", "extra": 1}'},
        {"rejected": "not one run_python call", "names": ["run_python", "run_python"], "content": "thinking"},
    ]


@pytest.mark.parametrize("limit", ["0", "-1"])
def test_output_cap_must_be_positive(tmp_path, limit):
    with pytest.raises(SystemExit):
        main(arguments(tmp_path / "report.json") + ["--max-output-tokens", limit], client=Parent(None))


def test_rejected_round_trace_keeps_only_plain_strings(workers, tmp_path):
    from unittest.mock import Mock

    odd = Mock(spec=str)
    call = Obj(id="1", function=Obj(name=odd, arguments="{}"))
    client = Parent(Obj(choices=[Obj(message=Obj(content=odd, tool_calls=[call, call]))]))
    with pytest.raises(RuntimeError, match="max turns"):
        main(arguments(tmp_path / "report.json"), client=client)
    assert client.calls == 2
    rows = [json.loads(line) for line in (tmp_path / "report.messages.jsonl").read_text().splitlines()]
    assert rows == [{"rejected": "not one run_python call", "names": [None, None], "content": None}] * 2
