"""Streaming and duplicate handling for the offline refusal summary."""
import json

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
