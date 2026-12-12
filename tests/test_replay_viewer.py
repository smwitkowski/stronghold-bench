import json

import pytest

from env.container import BridgeContainer
from eval.replay import replay_watch
from eval.replay_viewer import capture_frames, extract_log_frames, render_viewer_html


def episode(path):
    rows = [
        {"kind": "start", "scenario": {}, "scenario_name": "pvp", "seed": 5},
        {"kind": "input", "slice": 0, "player": 1, "cmd": "build", "args": {"x": 10, "y": 20, "building": "farm"}},
        {"kind": "submission", "slice": 0, "player": 1, "cmd": "build", "ok": False},
        {"kind": "input", "slice": 0, "player": 1, "cmd": "end_turn", "args": {}},
        {"kind": "input", "slice": 0, "player": 2, "cmd": "end_turn", "args": {}},
        {"kind": "slice", "slice": 0, "tick": 10, "match_over": None},
        {"kind": "input", "slice": 1, "player": 1, "cmd": "move", "args": {"x": 40, "y": 50}},
        {"kind": "command", "slice": 1, "player": 1, "cmd": "move", "ok": True},
        {"kind": "input", "slice": 1, "player": 1, "cmd": "end_turn", "args": {}},
        {"kind": "input", "slice": 1, "player": 2, "cmd": "end_turn", "args": {}},
        {"kind": "slice", "slice": 1, "tick": 20, "match_over": {"winner": 1}},
        {"kind": "match_end", "outcome": {"winner": 1}},
    ]
    path.write_text("".join(json.dumps(row)+"\n" for row in rows))
    return path


def replace_after_read(monkeypatch, source):
    """Simulate log rotation after the viewer finishes reading the episode."""
    from eval import verify

    original = verify._iter_log

    def read_then_replace(path):
        yield from original(path)
        if path == source:
            source.write_text('{"kind":"start","seed":99}\n')

    monkeypatch.setattr(verify, "_iter_log", read_then_replace)


def test_render_uses_initial_episode(tmp_path, monkeypatch):
    path = episode(tmp_path / "episode.jsonl")
    out = tmp_path / "viewer.html"
    replace_after_read(monkeypatch, path)
    render_viewer_html(path, out)
    assert '"tick":20' in out.read_text()


def test_render_raw_log_encodes_completed_slices_before_eof(tmp_path, monkeypatch):
    from eval import verify

    path = episode(tmp_path / "episode.jsonl")
    with path.open("a") as stream:
        stream.write('{"kind":"match_end","outcome":{"winner":2}}\n')
    expected = extract_log_frames(path)
    original = verify._iter_log

    def rows(path):
        first_command = None
        for row in original(path):
            if row.get("cmd") == "build" and row["kind"] == "input":
                first_command = row
            if row["kind"] == "match_end" and first_command is not None:
                # A later slice has closed; the first frame should be encoded.
                first_command.clear()
            yield row

    monkeypatch.setattr(verify, "_iter_log", rows)
    out = tmp_path / "viewer.html"
    render_viewer_html(path, out)
    data = out.read_text().split('type="application/json">', 1)[1].split("</script>", 1)[0]
    assert data == json.dumps(expected, separators=(",", ":"))
    header, first, last = json.loads(data)
    assert header["outcome"] == {"winner": 2}
    assert first["events"] == []
    assert last["events"] == [{"kind": "match_end", "outcome": {"winner": 2}}]


def test_render_encodes_captured_frames_as_read(tmp_path, monkeypatch):
    from eval import verify

    rows = [
        {"kind": "header", "source": "capture"},
        {"kind": "frame", "tick": 1, "events": ["</script> café"]},
        {"kind": "frame", "tick": 2, "units": [[1, 2, "worker", 3, 4, 5]]},
    ]

    def frames(path):
        yield rows[0]
        for row in rows[1:]:
            frame = row.copy()
            yield frame
            frame.clear()  # The renderer must have encoded it before requesting more.

    monkeypatch.setattr(verify, "_iter_log", frames)
    out = tmp_path / "viewer.html"
    render_viewer_html(tmp_path / "frames.jsonl", out)
    data = out.read_text().split('type="application/json">', 1)[1].split("</script>", 1)[0]
    assert data == json.dumps(rows, separators=(",", ":")).replace("<", "\\u003c")


@pytest.mark.parametrize(("content", "error"), [
    (" \n", ValueError),
    ('{"kind":"header"}\n{"kind":"frame"}\n{', json.JSONDecodeError),
    ('{"kind":"start"}\n{"kind":"slice","slice":0}\n{"kind":"slice","slice":1}\n{', json.JSONDecodeError),
    ('{"kind":"start"}\n{"kind":"slice","slice":0}\n{"kind":"start"}\n', ValueError),
])
def test_render_invalid_input_preserves_output(tmp_path, content, error):
    source = tmp_path / "frames.jsonl"
    source.write_text(content)
    out = tmp_path / "viewer.html"
    out.write_text("previous replay")
    with pytest.raises(error):
        render_viewer_html(source, out)
    assert out.read_text() == "previous replay"


def test_vnc_options():
    default = BridgeContainer(client_factory=lambda *args: None)
    assert default.vnc is False and default.vnc_port is None
    container = BridgeContainer(vnc=True, vnc_port=5901)
    assert container.vnc is True and container.vnc_port == 5901
    port = BridgeContainer(vnc=True).vnc_port
    assert port is not None and port > 0


def test_extract_consumes_slice_metadata_before_reading_next_row(monkeypatch):
    from eval import verify

    def rows(path):
        yield {"kind": "start"}
        # Reuse one slice record to expose buffering of the entire source.
        row = {"kind": "slice"}
        for number in range(3):
            row.update(slice=number, tick=10 * number)
            yield row
        yield {"kind": "match_end", "outcome": {"winner": 2}}

    monkeypatch.setattr(verify, "_iter_log", rows)
    header, *frames = extract_log_frames("episode.jsonl")
    assert [(f["slice"], f["tick"]) for f in frames] == [(0, 0), (1, 10), (2, 20)]
    assert header["outcome"] == {"winner": 2}
    assert frames[-1]["events"] == [{"kind": "match_end", "outcome": header["outcome"]}]


def test_extract_and_render(tmp_path):
    path = episode(tmp_path / "episode.jsonl")
    rows = extract_log_frames(path)
    assert rows[0]["outcome"] == {"winner": 1}
    assert [f["tick"] for f in rows[1:]] == [10, 20]
    assert rows[1]["markers"][0]["x"] == 10
    assert rows[2]["markers"][0]["y"] == 50
    assert any(c.get("ok") is False for c in rows[1]["commands"])
    frames = tmp_path / "frames.jsonl"
    frames.write_text("".join(json.dumps(row)+"\n" for row in rows))
    for source in (path, frames):
        out = tmp_path / "viewer.html"
        render_viewer_html(source, out, title="Replay <test>")
        text = out.read_text()
        assert "<canvas" in text and 'id="scrubber"' in text and 'application/json' in text
        assert '"tick":20' in text and "Replay &lt;test&gt;" in text
        assert "https://" not in text and "http://" not in text


def test_extract_preserves_order_and_defers_other_slices(tmp_path):
    deferred = {"kind": "command", "slice": 1, "cmd": "move", "args": {"x": 3, "y": 4}}
    unnumbered = {"kind": "input", "cmd": "end_turn"}
    timeout = {"kind": "timeout", "slice": 1}
    event = {"kind": "event", "slice": 0}
    end_turn = {"kind": "end_turn"}
    submission = {"kind": "submission", "slice": 1}
    rows = [
        {"kind": "start"},
        deferred, event, unnumbered, timeout, unnumbered,
        {"kind": "slice", "slice": 0},
        end_turn, submission,
        {"kind": "slice", "slice": 1},
    ]
    path = tmp_path / "interleaved.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    _, first, second = extract_log_frames(path)
    assert first["commands"] == [unnumbered, unnumbered]
    assert first["events"] == [event]
    assert first["markers"] == []
    assert second["commands"] == [deferred, submission]
    assert second["events"] == [timeout, end_turn]
    assert second["markers"] == [{"x": 3, "y": 4, "player": None, "type": "move"}]


def test_extract_does_not_rescan_deferred_events_at_each_slice():
    from eval.replay_viewer import _frames_from_rows

    lookups = 0

    class Event(dict):
        def get(self, key, default=None):
            nonlocal lookups
            if key == "slice":
                lookups += 1
            return super().get(key, default)

    events = [Event(kind="event", slice=i) for i in range(100)]
    slices = [{"kind": "slice", "slice": i} for i in range(len(events))]
    frames = _frames_from_rows([{"kind": "start"}, *reversed(events), *slices])
    assert [frame["events"] for frame in frames[1:]] == [[event] for event in events]
    assert lookups <= 2 * len(events)  # Once to defer, once at the matching slice.


@pytest.mark.parametrize("target", [2, None, [2], {"id": 2}])
def test_extract_consumes_deferred_records_once_in_log_order(tmp_path, target):
    early = {"kind": "event", "slice": target}
    later = {"kind": "timeout", "slice": target}
    unnumbered = {"kind": "end_turn"}
    boundary = {"kind": "slice", "slice": target}
    rows = [
        {"kind": "start"}, early, {"kind": "slice", "slice": 0},
        later, {"kind": "slice", "slice": 1}, unnumbered, boundary, boundary,
    ]
    path = tmp_path / "repeated.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    frames = extract_log_frames(path)
    assert [f["events"] for f in frames[1:]] == [[], [], [early, later, unnumbered], []]


def test_capture_preserves_unit_precedence_and_order(tmp_path, monkeypatch):
    from contextlib import nullcontext

    states = {
        1: {
            "lord_hp": 91,
            "units": [{"id": 5, "type": "lord", "hp": 0}],
            "unit_groups": [{"unit_ids": [99]}],  # ignored when own units are present
            "enemy": {
                "units": [{"id": 3, "type": "archer", "hp": 7}, {"id": 2, "type": "lord"}],
                "unit_groups": [{"unit_ids": [3, 4], "type": "archer", "x": 8, "y": 9}],
            },
        },
        2: {
            "lord_hp": 42,
            "unit_groups": [{"unit_ids": [4], "type": "Lord", "owner": 1, "x": 6, "y": 7}],
        },
    }

    def play(entries, start, slices, container, capture):
        capture(slices[0], states)

    monkeypatch.setattr("eval.replay_viewer._play_slices", play)
    output = tmp_path / "frames.jsonl"
    frames = capture_frames(episode(tmp_path / "episode.jsonl"), output, container_factory=lambda *_: nullcontext())
    # Later observations replace a row without moving it in the timeline.
    assert frames[1]["units"] == [
        [5, 1, "lord", None, None, 0],
        [3, 2, "archer", 8, 9, None],
        [2, 2, "lord", None, None, None],
        [4, 1, "Lord", 6, 7, 42],
    ]
    expected = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in frames)
    assert output.read_text(encoding="utf-8") == expected


def test_capture_late_encoding_error_preserves_output(tmp_path, monkeypatch):
    from contextlib import nullcontext

    def play(entries, start, slices, container, capture):
        capture(slices[0], {1: {"gold": 100}})
        capture(slices[1], {1: {"stock": object()}})

    monkeypatch.setattr("eval.replay_viewer._play_slices", play)
    output = tmp_path / "frames.jsonl"
    output.write_bytes(b"prior capture\n")
    with pytest.raises(TypeError, match="not JSON serializable"):
        capture_frames(episode(tmp_path / "episode.jsonl"), output, container_factory=lambda *_: nullcontext())
    assert output.read_bytes() == b"prior capture\n"


def test_watch_and_capture(tmp_path, monkeypatch):
    calls, seen, delays = [], [], []
    class Player:
        def __init__(self, seat): self.seat = seat
        def _call(self, cmd, **args):
            calls.append((self.seat, cmd))
            if cmd == "build": raise ValueError("refused")
        def state(self): return {"gold": 100, "units": [{"id": self.seat, "owner": self.seat, "type": "lord", "x": 3, "y": 4, "hp": 99}], "buildings": []}
        def close(self): pass
    class Container:
        def __init__(self, scenario, seed, **kwargs): calls.append((scenario, seed, kwargs))
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def client(self, seat): return Player(seat)
    monkeypatch.setattr("time.sleep", delays.append)
    path = episode(tmp_path / "episode.jsonl")
    replay_watch(path, vnc_port=5901, slice_delay=2, start_slice=1, container_factory=Container, on_slice=lambda entry, states: seen.append(entry["slice"]))
    assert seen == [1] and delays == [2]
    assert calls[0] == ("pvp", 5, {"vnc": True, "vnc_port": 5901})
    assert len([c for c in calls if len(c)==2 and c[1] == "end_turn"]) == 4
    output = tmp_path / "frames.jsonl"
    replace_after_read(monkeypatch, path)
    capture_frames(path, output, container_factory=Container)
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert rows[1]["players"]["1"]["gold"] == 100
    assert len(rows[1]["units"]) == 2
