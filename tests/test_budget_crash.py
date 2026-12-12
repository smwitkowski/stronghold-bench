"""Resume a league after a writer exits without closing its ledger."""

import fcntl
import json
import multiprocessing
import os
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from eval import league


def _exit_after_sync(spend, stop_at):
    # Run only in the spawned writer. Skip Python cleanup while the file is locked.
    syncs = 0

    def sync(fd):
        nonlocal syncs
        os.fsync(fd)
        syncs += 1
        if syncs == stop_at:
            os._exit(73)

    with patch.object(league, "os", SimpleNamespace(fsync=sync)):
        meter = league.BudgetMeter(spend, 1, {"m": [1, 1]})
        reserved = meter.reserve("m", 500_000, 0)
        meter.record_actual("m", 750_000, 0, reserved_charge=reserved)


@pytest.mark.parametrize("stop_at, spend_charges, usage_charges, remaining", [
    pytest.param(1, ["0.5"], [], 500_000, id="reservation"),
    pytest.param(2, ["0.5", "0.25"], [], 250_000, id="overage-before-usage"),
    pytest.param(3, ["0.5", "0.25"], ["0.75"], 250_000, id="usage"),
])
def test_resume_after_writer_exit(tmp_path, stop_at, spend_charges, usage_charges, remaining):
    spend = tmp_path / "spend.jsonl"
    usage = tmp_path / "usage.jsonl"
    writer = multiprocessing.get_context("spawn").Process(target=_exit_after_sync, args=(spend, stop_at))
    writer.start()
    try:
        writer.join(timeout=15)
        assert writer.exitcode == 73
    finally:
        if writer.is_alive():
            writer.kill()
            writer.join()
        writer.close()

    for path, expected in ((spend, spend_charges), (usage, usage_charges)):
        if not expected:
            assert not path.exists() or not path.read_bytes()
            continue
        with path.open() as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert [Decimal(json.loads(line)["charge"]) for line in stream] == list(map(Decimal, expected))

    # Usage is an audit record, not a second debit for the same request.
    resumed = league.BudgetMeter(spend, 1, {"m": [1, 1]})
    with pytest.raises(ValueError, match="budget exceeded"):
        resumed.reserve("m", remaining + 1, 0)
    assert resumed.reserve("m", remaining, 0) == Decimal(remaining) / 1_000_000
