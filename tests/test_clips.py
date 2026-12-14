import json

import pytest

from eval.clips import plan, running_spans, select_filter


def mark(kind, slice_, tick, x=10, y=20):
    return {"kind": kind, "slice": slice_, "tick": tick, "label": kind, "x": x, "y": y, "players": [1]}


def test_plan_takes_best_kinds_without_overlap_in_match_order():
    marks = [mark("siege", 10, 2000), mark("lord_damage", 38, 7700), mark("lord_kill", 39, 7828),
             mark("economy", 3, 800), mark("breach", 20, 4000, x=None, y=None), mark("breach", 30, 6000)]
    clips = plan(marks, end_tick=7828, match="m", top=3)
    # lord kill first, then the breach; lord damage overlaps the kill's window; a mark without a tile is never filmed
    assert [c["kind"] for c in clips] == ["siege", "breach", "lord_kill"]
    kill = clips[-1]
    assert (kill["id"], kill["from_tick"], kill["to_tick"]) == ("m-lord-kill-s39", 7608, 7828)  # tail capped at the end
    assert [c["kind"] for c in plan(marks, end_tick=7828, match="m", top=1)] == ["lord_kill"]


def test_running_spans_cut_pauses_and_keep_the_window():
    # (wall time, match tick): runs 0-200, pauses at 200 for 0.5 s, runs 200-400
    samples = [(0.0, 0), (1.0, 100), (2.0, 200), (2.25, 200), (2.5, 200), (3.5, 300), (4.5, 400)]
    assert running_spans(samples, 100, 400) == [(1.0, 2.0), (2.5, 4.5)]
    assert running_spans(samples, 0, 100) == [(0.0, 1.0)]
    assert select_filter([(1.0, 2.0), (2.5, 4.5)], 0.5, 25) == \
        "select='between(t,0.500,1.500)+between(t,2.000,4.000)',setpts=N*1.0000/25/TB"


def test_cut_ends_at_the_end_or_puts_the_peak_two_fifths_in():
    from eval.clips import cut
    assert cut(7.0, 5.0) == (2.0, 7.0)
    assert cut(7.0, 5.0, at=3.0) == (1.0, 6.0)
    assert cut(7.0, 5.0, at=0.5) == (0.0, 5.0) and cut(7.0, 5.0, at=6.5) == (2.0, 7.0)  # clamped to the timeline
    assert cut(3.0, 5.0, at=1.0) == (0.0, 3.0)


def signed(key, tick, mac=None):
    import hashlib, hmac, json
    rows, prev = [], ""
    for seq, row in enumerate([{"kind": "start", "scenario": {}, "seed": 1, "tick": 0, "scenario_name": "s", "scenario_sha256": "x"},
                               {"kind": "slice", "slice": 0, "tick": tick, "fingerprint": "f", "match_over": None}]):
        row = {**row, "seq": seq, "prev": prev}
        row["mac"] = prev = hmac.new(key, json.dumps(row, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        rows.append(row)
    if mac is not None:
        rows[-1]["mac"] = mac
    return rows


def test_unauthenticated_original_checks_records_not_macs():
    from eval.replay import compare
    assert compare(signed(b"lost", 200), signed(b"new", 200), None, b"new") == "REPLAY-SAME (unauthenticated original)"
    with pytest.raises(ValueError, match="slice 0 tick"):
        compare(signed(b"lost", 200), signed(b"new", 201), None, b"new")


def test_keyless_compare_reports_authentication_and_checks_mac_shape():
    from eval.replay import UNAUTHENTICATED, compare, unauthenticated
    from eval.verify import verify
    audit = unauthenticated(signed(b"lost", 200))
    assert audit["valid"] is True and audit["authenticated"] is False and UNAUTHENTICATED != "REPLAY-SAME"
    for mac in ("", "zz", "A" * 64, "0" * 63):  # Astra: an empty final MAC passed as REPLAY-SAME
        assert unauthenticated(signed(b"lost", 200, mac))["valid"] is False
        with pytest.raises(ValueError, match="invalid log"):
            compare(signed(b"lost", 200, mac), signed(b"new", 200), None, b"new")
    with pytest.raises(ValueError, match="replay_key"):  # was a low-level TypeError
        compare(signed(b"lost", 200), signed(b"new", 200), None)
    # keyed callers as on main: plain REPLAY-SAME, and the key must verify
    assert compare(signed(b"k", 200), signed(b"k2", 200), b"k", b"k2") == "REPLAY-SAME"
    assert compare(signed(b"k", 200), signed(b"k", 200), b"k") == "REPLAY-SAME"
    assert verify(signed(b"k", 200), b"k")["valid"] and "authenticated" not in verify(signed(b"k", 200), b"k")
    with pytest.raises(ValueError, match="invalid log"):
        compare(signed(b"k", 200), signed(b"k2", 200), b"wrong", b"k2")


# ---- film inputs (Astra High 2, 3, 6, 7; Medium 9)

F0, F1, OTHER = "0" * 64, "1" * 64, "2" * 64  # slice fingerprints


def episode(path, scenario="cpu-wolf-height", seed=2, ticks=(200, 400), fingerprints=(F0, F1)):
    rows = [{"kind": "start", "scenario": {"slice_ticks": 200}, "scenario_name": scenario, "seed": seed, "tick": 0}]
    for i, (tick, fp) in enumerate(zip(ticks, fingerprints)):
        rows += [{"kind": "input", "slice": i, "player": 1, "cmd": "end_turn", "args": {}},
                 {"kind": "slice", "slice": i, "tick": tick, "fingerprint": fp, "match_over": None}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def replay_rows(path, scenario="cpu-wolf-height", seed=2, ticks=(200, 400), fingerprints=(None, None), slice_ticks=200):
    rows = [{"kind": "header", "format": 1, "scenario": scenario, "seed": seed, "slice_ticks": slice_ticks, "static": {}}]
    for i, (tick, fp) in enumerate(zip(ticks, fingerprints)):
        frame = {"kind": "frame", "slice": i, "tick": tick, "players": {}, "units": None, "buildings": None,
                 "commands": [], "events": []}
        rows.append({**frame, "fingerprint": fp} if fp else frame)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def no_capture(*args, **kwargs):
    raise AssertionError("capture started before the inputs were checked")


def test_film_names_every_output_from_a_public_stem(tmp_path):
    from eval.clips import clip_file, clip_id, public_stem
    assert clip_file("rush-vs-turtle-s1-1", "lord_kill", 39, "mp4") == "rush-vs-turtle-s1-1-lord-kill-s39.clip.mp4"
    for bad in ("../alice@example.invalid", "/Users/example/private", "Rush", "a--b", "a_b", "-a", "a.b", "", None, "x" * 200):
        with pytest.raises(ValueError):
            public_stem(bad)
    for ext in ("key", "html", "json", "MP4", "../x"):
        with pytest.raises(ValueError):
            clip_file("m", "breach", 1, ext)
    with pytest.raises(ValueError):
        clip_id("m", "../x", 1)
    with pytest.raises(ValueError):
        clip_id("m", "breach", True)


def test_film_validates_match_scenario_and_numbers_before_capture(tmp_path):
    from eval.clips import film
    out = tmp_path / "out"
    wolf = episode(tmp_path / "w.episode.jsonl")
    for match in ("../alice@example.invalid", "/Users/example/private"):  # Astra: wrote alice@example.invalid.clips.json above out
        with pytest.raises(ValueError, match="public stem"):
            film(wolf, out, match=match, container_factory=no_capture)
    assert not any(tmp_path.rglob("*.clips.json"))
    private = episode(tmp_path / "p.episode.jsonl", scenario="/Users/example/private")
    with pytest.raises(ValueError, match="scenario"):
        film(private, out, match="m", container_factory=no_capture)
    for bad in ({"fps": "25"}, {"width": -1}, {"tps": 0}, {"region": "1024x576+0,0;rm"}, {"formats": ("mp4", "../x")}):
        with pytest.raises(ValueError):
            film(wolf, out, match="m", container_factory=no_capture, **bad)


def test_film_refuses_an_output_inside_the_repo_and_git_ignores_its_files(tmp_path):
    import subprocess
    from pathlib import Path
    from eval.clips import film, output_dir
    repo = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="inside a checkout"):
        film(episode(tmp_path / "w.episode.jsonl"), repo / "clips", match="m", container_factory=no_capture)
    with pytest.raises(ValueError, match="inside a checkout"):
        output_dir(repo / "runs" / ".." / "site")
    assert output_dir(tmp_path / "out") == (tmp_path / "out").resolve()
    outputs = ["clips/m-breach-s1.clip.mp4", "clips/m-breach-s1.clip.webm", "clips/m-breach-s1.clip.webp",
               "clips/m-breach-s1.clip.png", "clips/m-breach-s1.clip.jpg", "clips/m-breach-s1.clip.mkv", "clips/m.clips.json",
               "clips/.clips-tmp-ab12/m-breach-s1.clip.mkv"]
    ignored = subprocess.run(["git", "check-ignore", "--no-index", *outputs, "site/art.png", "site/a.mp4"], cwd=repo,
                             capture_output=True, text=True).stdout.split()
    assert ignored == outputs  # the clip family only: other artwork stays visible to git


def test_explicit_replay_rows_must_be_the_episodes(tmp_path):
    from eval.clips import plan_episode
    wolf = episode(tmp_path / "w.episode.jsonl")
    cases = {"rush": dict(scenario="pvp-ltn-fast", seed=1),  # Astra: Wolf planned with the Rush rows
             "seed": dict(seed=3), "slice length": dict(slice_ticks=100), "ticks": dict(ticks=(200, 401)),
             "fingerprint": dict(fingerprints=(F0, OTHER)), "short": dict(ticks=(200,), fingerprints=(None,))}
    for name, kw in cases.items():
        with pytest.raises(ValueError, match="replay rows"):
            plan_episode(wolf, match="m", replay=replay_rows(tmp_path / f"{name}.replay.jsonl", **kw))
    assert plan_episode(wolf, match="m", replay=replay_rows(tmp_path / "ok.replay.jsonl", fingerprints=(F0, None))) == []


def test_film_takes_only_this_matchs_highlights(tmp_path, monkeypatch):
    import eval.clips as clips
    wolf = episode(tmp_path / "w.episode.jsonl")
    ours = mark("lord_kill", 1, 400, x=199, y=238)
    monkeypatch.setattr(clips, "highlights", lambda rows: [ours])
    planned = clips.plan_episode(wolf, match="m")
    assert [c["id"] for c in planned] == ["m-lord-kill-s1"]
    rush = {**planned[0], "x": 138, "y": 207}  # same slice and tick, another match's target tile
    for clip in (rush, {**planned[0], "players": [2]}, {**planned[0], "id": "other-lord-kill-s1"},
                 {**planned[0], "tick": 401}, {**planned[0], "label": "<script>"}):
        with pytest.raises(ValueError, match="clip"):
            clips.film(wolf, tmp_path / "out", match="m", clips=[clip], container_factory=no_capture)
    with pytest.raises(AssertionError, match="capture started"):  # the planned clip passes every check
        clips.film(wolf, tmp_path / "out", match="m", clips=planned, container_factory=no_capture)


def test_manifest_entries_are_built_from_checked_fields(tmp_path):
    from eval.clips import manifest_clip
    clip = {**mark("breach", 3, 600), "id": "m-breach-s3", "from_tick": 380, "to_tick": 660, "secret": "/Users/x", "players": [2]}
    media = tmp_path / "m-breach-s3.clip.mp4"
    media.write_bytes(b"x" * 10)
    (tmp_path / "m-breach-s3.clip.png").write_bytes(b"p")
    entry = manifest_clip("m", clip, (1, 6), {"mp4": (media, {"codec": "h264", "width": 640, "height": 360, "duration": 5.0,
                                                                "start": 1.7e9, "path": "/Users/x"})}, tmp_path / "m-breach-s3.clip.png")
    assert entry == {"id": "m-breach-s3", "kind": "breach", "label": "breach", "slice": 3, "tick": 600, "x": 10, "y": 20,
                     "players": [2], "from_tick": 380, "to_tick": 660, "cut": [1.0, 6.0], "poster": "m-breach-s3.clip.png",
                     "media": {"mp4": {"src": "m-breach-s3.clip.mp4", "bytes": 10, "width": 640, "height": 360, "codec": "h264",
                                       "duration": 5.0}}}


def test_log_key_comes_from_a_private_file_never_argv(tmp_path):
    import os
    from eval.clips import main, read_key
    key = tmp_path / "k"
    key.write_bytes(b"secret\n")
    os.chmod(key, 0o644)
    with pytest.raises(ValueError, match="private"):
        read_key(key)
    os.chmod(key, 0o600)
    assert read_key(key) == b"secret"
    with pytest.raises(SystemExit):  # no --key: a key on the command line shows in ps and shell history
        main(["plan", str(episode(tmp_path / "w.episode.jsonl")), "--match", "m", "--key", "secret"])


def test_first_camera_target_off_the_map_takes_the_nearest_tile(monkeypatch):
    from bridge import view
    import eval.clips as clips

    def grid(cls, game, center):  # a one-tile map; the real constructor would look() at the centre first
        return cls({(0, 0): (100, 50)}, {(100, 50): (0, 0)}, center)
    monkeypatch.setattr(view.Camera, "from_game", classmethod(grid))
    camera = clips.Camera(1, (1, 1))  # Astra: raised GameError "(1,1) is off the map"
    writes = {}
    camera.memory = type("M", (), {"i32": staticmethod(lambda pid, a: 10), "write_i32": staticmethod(lambda pid, a, v: writes.update({a: v}))})
    assert camera.aim(1, 1) == ((50 - 10) * 32, (100 - 10) * 8)
    assert writes == {clips.VRS + 0x78: 1280, clips.VRS + 0x7C: 720}
