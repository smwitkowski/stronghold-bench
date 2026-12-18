import json
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace as Obj

import pytest

from eval.repl_analyze import Dataset, main
from repl.sandbox import IMAGE

FIXTURE = Path(__file__).parent / "fixtures" / "repl"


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
    data = Dataset(root)
    orders = root / "orders.jsonl"
    row = json.loads(orders.read_text().splitlines()[0])
    row["args"]["private-sentinel"] = "private-sentinel"
    orders.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="invalid public row") as exc:
        data.grep_orders(".*")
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
        main(args[:i] + args[i+2:], client=object())
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("missing", ["sub", "parent"])
def test_prices_cover_both(tmp_path, missing):
    args = arguments(tmp_path / "out.json")
    args[args.index("--prices")+1] = json.dumps({missing: [1, 2]})
    with pytest.raises(SystemExit):
        main(args, client=object())


def test_prior_spend_stops_dispatch(tmp_path):
    ledger = tmp_path / "spend.jsonl"
    ledger.write_text('{"charge":"1"}\n')
    with pytest.raises(ValueError, match="budget exceeded"):
        main(arguments(tmp_path / "out.json"), client=object())
    assert ledger.read_text() == '{"charge":"1"}\n'


COMMON = """
runs = list_runs()
stats = cohort_stats()
timeouts = [r['run'] for r in runs if r['status']=='timeout']
assert llm_query('private-sentinel') == 'ok'
print(len(runs), stats['accepted'], len(timeouts))
ids = ['run-9999999']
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
    def __init__(self, task):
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
                code = COMMON + SCRIPTS[self.task] + "\nFINAL(report)"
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
def test_submission_retry(tmp_path, task):
    numbers, report = exercise(FIXTURE, tmp_path / "report.json", task)
    assert numbers == [2, 3, 1]
    if task == "diagnostics":
        assert report["findings"][0]["evidence_runs"] == ["run-1"]
    else:
        assert report["skills"][0]["supporting_runs"] == ["run-1"]


def test_docker(tmp_path):
    if not shutil.which("docker") or subprocess.run(
            ["docker", "image", "inspect", IMAGE], capture_output=True).returncode:
        pytest.skip("local Docker REPL image unavailable")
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


def test_turn_limit_keeps_ledger_without_report(tmp_path):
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
    root.rename(tmp_path / "original")
    root.symlink_to(FIXTURE)
    with pytest.raises(ValueError):
        data.load_run("run-1")
