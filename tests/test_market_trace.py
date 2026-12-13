import json

import pytest

from eval.market_trace import main, summarize


def log(*records):
    return [dict(seq=0, kind="start")] + [dict(seq=i, **r) for i, r in enumerate(records, 1)]


def build(seq, player=1, error=None, turn=0):
    common = dict(player=player, slice=turn, cmd="build")
    return [dict(kind="input", args={"building": "market"}, **common),
            dict(kind="submission", input_seq=seq, ok=error is None, error=error, queue_order=0, **common)]


def blocked(seq, player=1, turn=0):
    common = dict(player=player, slice=turn, cmd="trade")
    return [dict(kind="input", args={"good": "wood", "qty": 5}, **common),
            dict(kind="submission", input_seq=seq, ok=False, error="you need a market to trade", **common)]


def execution(ok):
    return dict(kind="command", cmd="build", player=1, slice=0, queue_order=0, input_seq=1, ok=ok)


@pytest.mark.parametrize("ok", [True, False])
def test_pending_market_is_not_classified_by_future_execution(ok):
    rows = log(*build(1), *blocked(3), *blocked(5, player=2), execution(ok), *blocked(8, turn=1))
    stats = summarize(rows)
    assert stats["market_required"] == stats["market_required_buying_wood"] == 3
    assert stats["previous_market_none"] == stats["previous_market_pending"] == 1
    assert stats["previous_market_execution_ok" if ok else "previous_market_execution_failed"] == 1
    assert stats["queued_without_execution"] == 0


def test_wood_shortfall_and_other_rejections_stay_distinct():
    rows = log(*build(1, error="market needs 5 wood, 0 stone, 0 gold; have 4, 50, 3088"),
               *blocked(3), *build(5, error="private placement details"), *blocked(7, turn=1))
    stats = summarize(rows)
    assert stats["market_wood_shortfall"] == stats["previous_market_wood_shortfall"] == 1
    assert stats["market_other_rejection"] == stats["previous_market_other_rejection"] == 1
    assert "private" not in json.dumps(stats)


def test_unfinished_match_and_no_cross_match_history(tmp_path, capsys):
    paths = []
    for i, rows in enumerate([log(*build(1)), log(*blocked(1))]):
        path = tmp_path / f"{i}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        paths.append(str(path))
    main(paths)
    counts = json.loads(capsys.readouterr().out)
    assert counts["queued_without_execution"] == 1
    assert counts["previous_market_none"] == 1


@pytest.mark.parametrize("change", [{"player": 2}, {"slice": 1}, {"input_seq": True}, {"seq": 10},
                                     {"input_seq": None}, {"cmd": "trade"}])
def test_reject_ambiguous_joins(change):
    rows = log(*build(1))
    rows[2].update(change)
    with pytest.raises(ValueError):
        summarize(rows)


def test_reject_duplicate_execution_or_rejected_order_execution():
    for rows in (log(*build(1), execution(True), execution(True)),
                 log(*build(1, error="refused"), execution(False))):
        with pytest.raises(ValueError):
            summarize(rows)


def legacy(*records):
    rows = log(*records)
    for row in rows:
        if row["kind"] in ("submission", "command"):
            row.pop("input_seq")
            row.pop("queue_order", None)
            row["stage"] = "exec" if row["kind"] == "command" else "submit"
    return rows


def test_legacy_submission_mode_does_not_treat_command_as_proof_of_execution(tmp_path, capsys):
    rows = legacy(*build(1), *blocked(3), execution(True), *blocked(6, turn=1))
    with pytest.raises(ValueError, match="unlinked"):
        summarize(rows)
    path = tmp_path / "legacy.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    main(["--legacy-adjacent", str(path)])
    result = json.loads(capsys.readouterr().out)
    assert result["legacy_adjacent_submissions"] == 3
    assert result["legacy_commands_unlinked"] == 1
    assert result["previous_market_pending"] == result["previous_market_execution_unknown"] == 1
    assert "queued_without_execution" not in result and "market_executed" not in result


def test_legacy_mode_requires_matching_immediately_preceding_input():
    submission = legacy(*build(1))[2]
    submission.pop("seq")
    for rows in [log(*build(1)), log(build(1)[0], {"kind": "event"}, submission),
                 log(build(1)[0], dict(submission, player=2)), log(build(1)[0], dict(submission, slice=7)),
                 log(build(1)[0], dict(submission, cmd="trade")),
                 log(dict(execution(True), result={"ok": True}))]:
        with pytest.raises(ValueError):
            summarize(rows, legacy_adjacent=True)


def gold_rejection(seq, *, player=1, turn=0, qty=10, good="wood", balance=6):
    request, receipt = blocked(seq, player=player, turn=turn)
    request["args"] = {"good": good, "qty": qty}
    receipt["error"] = f"{qty} {good} cost {qty * 2} gold (10 per 5); you have {balance} not yet spent"
    return request, receipt


@pytest.mark.parametrize("use_legacy", [False, True])
def test_gold_repeats_compare_last_same_purchase_within_one_seat_and_slice(use_legacy):
    rows = (legacy if use_legacy else log)(
        *gold_rejection(1), *gold_rejection(3, player=2), *gold_rejection(5, good="stone"),
        *gold_rejection(7, qty=5), *gold_rejection(9), *gold_rejection(11, balance=10),
        *gold_rejection(13, balance=10), *gold_rejection(15, turn=1, balance=10))
    result = summarize(rows, legacy_adjacent=use_legacy)
    assert result["trade_gold_shortfall"] == result["trade_rejected"] == 8
    assert result["trade_gold_below_one_lot"] == 5
    assert result["trade_gold_repeat"] == 3
    assert result["trade_gold_repeat_unchanged"] == 2
    assert result["market_required"] == 0


def test_gold_counts_require_matching_arguments_and_consistent_refusal():
    changes = [("10 wood", "5 wood"), ("10 wood", "10 stone"), ("20 gold", "15 gold"),
               ("have 6", "have 20"), ("have 6", "have " + "9" * 5000), ("spent", "spent private")]
    for old, new in changes:
        request, receipt = gold_rejection(1)
        receipt["error"] = receipt["error"].replace(old, new)
        stats = summarize(log(request, receipt))
        assert stats["trade_rejected"] == 1 and not stats["trade_gold_shortfall"]
        assert "private" not in json.dumps(stats)
    for qty in (0, -10, 6, 505, True, [], "10"):
        request, receipt = gold_rejection(1)
        request["args"]["qty"] = qty
        assert not summarize(log(request, receipt))["trade_gold_shortfall"]
    request, receipt = gold_rejection(1)
    receipt.update(ok=True, queue_order=0)
    assert not summarize(log(request, receipt))["trade_gold_shortfall"]


def test_market_cost_needs_a_complete_receipt_and_bounded_numbers():
    prefix = "market needs 5 wood, 0 stone, 0 gold; have "
    for suffix in ("4, 12,", "4, 12, 4 private", "1" * 5000 + ", 12, 4", "5, 12, 4"):
        assert summarize(log(*build(1, error=prefix + suffix)))["market_other_rejection"] == 1
    assert summarize(log(*build(1, error=prefix + "-1, 12, 4")))["market_wood_shortfall"] == 1
