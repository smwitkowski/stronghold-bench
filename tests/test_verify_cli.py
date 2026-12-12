"""Streaming and duplicate handling for the offline refusal summary."""
import json
import weakref

import pytest

from eval import verify


@pytest.mark.parametrize("directory", [False, True])
def test_summary_receives_first_row_before_later_parse_error(tmp_path, monkeypatch, capsys, directory):
    path = tmp_path / "m.jsonl"
    path.write_text('\n{"kind":"start"}\ninvalid\n')
    (tmp_path / "results.jsonl").write_text('{"match_id":"m"}\n')
    seen = []
    monkeypatch.setattr(verify, "refusal_summary", seen.extend)

    with pytest.raises(json.JSONDecodeError):
        verify.main([str(tmp_path if directory else path)])
    assert seen == [{"kind": "start"}]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("name", ["single.jsonl", "results.jsonl", "m.jsonl", "m.error.jsonl"])
def test_summary_closes_stream_on_invalid_row(tmp_path, monkeypatch, capsys, name):
    (tmp_path / "results.jsonl").write_text('{"match_id":"m"}\n')
    path = tmp_path / name
    path.write_text("null\n{}\n")
    read = verify._iter_log
    rows = read(path)
    monkeypatch.setattr(verify, "_iter_log", lambda p: rows if p == path else read(p))

    # Keep the traceback alive so GC cannot close the directory iterator for us.
    with pytest.raises(AttributeError) as _exc:
        verify.main([str(path if name == "single.jsonl" else tmp_path)])
    assert list(rows) == []
    assert capsys.readouterr().out == ""


def test_summary_skips_only_byte_identical_error_logs(tmp_path, capsys):
    ids = ["prefix", "newline", "error_only", "prefix"]
    (tmp_path / "results.jsonl").write_text(
        "".join(json.dumps({"match_id": name}) + "\n" for name in ids)
    )
    event = b'{"kind":"event","type":"trade_refused"}\n'
    (tmp_path / "prefix.jsonl").write_bytes(event)
    (tmp_path / "prefix.error.jsonl").write_bytes(event * 2)
    (tmp_path / "newline.jsonl").write_bytes(event)
    (tmp_path / "newline.error.jsonl").write_bytes(event.replace(b"\n", b"\r\n"))
    (tmp_path / "error_only.error.jsonl").write_bytes(event)

    verify.main([str(tmp_path)])
    assert json.loads(capsys.readouterr().out)["events"]["trade_refused"] == 6


@pytest.mark.parametrize(("suffix", "count"), [(b'a"}\n', 1), (b'b"}\n', 2), (b'a"}', 2)])
def test_summary_compares_long_rows_through_the_last_byte(tmp_path, capsys, suffix, count):
    (tmp_path / "results.jsonl").write_text('{"match_id":"m"}\n')
    prefix = b'{"kind":"event","type":"order_stalled","detail":"' + b'x' * (128 * 1024)
    (tmp_path / "m.jsonl").write_bytes(prefix + b'a"}\n')
    (tmp_path / "m.error.jsonl").write_bytes(prefix + suffix)

    verify.main([str(tmp_path)])
    assert json.loads(capsys.readouterr().out)["events"]["order_stalled"] == count


def test_directory_drops_result_payloads_but_keeps_first_seen_order(tmp_path, monkeypatch):
    class Payload:
        pass

    payloads = weakref.WeakSet()

    def records(path):
        if path.name == "results.jsonl":
            for name in ("z", "a", "z"):
                payload = Payload()
                payloads.add(payload)
                yield {"match_id": name, "stats": payload}
        else:
            assert not payloads, "result metadata retained while reading match logs"
            yield {"source": path.name}

    monkeypatch.setattr(verify, "_iter_log", records)
    (tmp_path / "z.jsonl").touch()
    (tmp_path / "a.jsonl").touch()
    assert list(verify._directory_entries(tmp_path)) == [
        {"source": "z.jsonl"}, {"source": "a.jsonl"},
    ]


def test_missing_id_fails_at_its_position_after_indexing(tmp_path):
    (tmp_path / "results.jsonl").write_text('{"match_id":"m"}\n{}\n')
    (tmp_path / "m.jsonl").write_text('{"kind":"start"}\n')
    entries = verify._directory_entries(tmp_path)
    assert next(entries) == {"kind": "start"}
    with pytest.raises(KeyError, match="match_id"):
        next(entries)
