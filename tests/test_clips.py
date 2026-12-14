import json
from pathlib import Path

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


def episode(path, scenario="cpu-wolf-height", seed=2, ticks=(200, 400), fingerprints=(F0, F1), rules=None):
    rows = [{"kind": "start", "scenario": rules or {"slice_ticks": 200}, "scenario_name": scenario, "seed": seed, "tick": 0}]
    for i, (tick, fp) in enumerate(zip(ticks, fingerprints)):
        rows += [{"kind": "input", "slice": i, "player": 1, "cmd": "set_tax", "args": {"level": i}},
                 {"kind": "input", "slice": i, "player": 1, "cmd": "end_turn", "args": {}},
                 {"kind": "slice", "slice": i, "tick": tick, "fingerprint": fp, "match_over": None}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def replay_rows(path, scenario="cpu-wolf-height", seed=2, ticks=(200, 400), fingerprints=(F0, F1), slice_ticks=200,
                units=None, kinds=None):
    rows = [{"kind": "header", "format": 1, "scenario": scenario, "seed": seed, "slice_ticks": slice_ticks, "static": {}}]
    if slice_ticks == "missing":
        del rows[0]["slice_ticks"]
    for i, (tick, fp) in enumerate(zip(ticks, fingerprints)):
        frame = {"kind": kinds[i] if kinds else "frame", "slice": i, "tick": tick, "players": {},
                 "units": units[i] if units else None, "buildings": None, "commands": [], "events": []}
        rows.append({**frame, "fingerprint": fp} if fp else frame)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def no_capture(*args, **kwargs):
    raise AssertionError("capture started before the inputs were checked")


def test_film_names_every_output_from_a_public_stem(tmp_path):
    from eval.clips import clip_file, clip_id, public_stem
    assert clip_file("rush-vs-turtle-s1-1", "lord_kill", 39, "mp4") == "rush-vs-turtle-s1-1-lord-kill-s39.clip.mp4"
    for bad in ("../alice@example.invalid", str(tmp_path / "private"), "Rush", "a--b", "a_b", "-a", "a.b", "", None, "x" * 200):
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
    for match in ("../alice@example.invalid", str(tmp_path / "private")):  # Astra: wrote alice@example.invalid.clips.json above out
        with pytest.raises(ValueError, match="public stem"):
            film(wolf, out, match=match, container_factory=no_capture)
    assert not any(tmp_path.rglob("*.clips.json"))
    private = episode(tmp_path / "p.episode.jsonl", scenario=str(tmp_path / "private"))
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
             "fingerprint": dict(fingerprints=(F0, OTHER)), "short": dict(ticks=(200,), fingerprints=(F0,)),
             # Astra delta: the projection dropped a malformed fingerprint or slice length, so the rows passed
             "63 hex": dict(fingerprints=(F0, "0" * 63)), "upper hex": dict(fingerprints=(F0, "A" * 64)),
             "not a string": dict(fingerprints=(F0, 1)), "no fingerprint": dict(fingerprints=(F0, None)),
             "slice length string": dict(slice_ticks="200"), "seed bool": dict(seed=True, ticks=(200, 400)),
             # Astra delta 2: a null or missing slice length skipped the check
             "slice length null": dict(slice_ticks=None), "slice length missing": dict(slice_ticks="missing")}
    for name, kw in cases.items():
        with pytest.raises(ValueError, match="replay rows"):
            plan_episode(wolf, match="m", replay=replay_rows(tmp_path / f"{name}.replay.jsonl", **kw))
    assert plan_episode(wolf, match="m", replay=replay_rows(tmp_path / "ok.replay.jsonl")) == []
    # the effective slice length (mvm's, as the referee reads it), not a top-level value beside it
    mvm = episode(tmp_path / "mvm.episode.jsonl", rules={"slice_ticks": 99, "mvm": {"slice_ticks": 100}})
    assert plan_episode(mvm, match="m", replay=replay_rows(tmp_path / "mvm.replay.jsonl", slice_ticks=100)) == []
    with pytest.raises(ValueError, match="slice length"):
        plan_episode(mvm, match="m", replay=replay_rows(tmp_path / "mvm99.replay.jsonl", slice_ticks=99))


def test_film_takes_only_this_matchs_highlights(tmp_path, monkeypatch):
    import eval.clips as clips
    wolf = episode(tmp_path / "w.episode.jsonl")
    ours = mark("lord_kill", 1, 400, x=199, y=238)
    monkeypatch.setattr(clips, "highlights", lambda rows: [ours])
    planned = clips.plan_episode(wolf, match="m")
    assert [c["id"] for c in planned] == ["m-lord-kill-s1"]
    rush = {**planned[0], "x": 138, "y": 207}  # same slice and tick, another match's target tile
    for clip in (rush, {**planned[0], "players": [2]}, {**planned[0], "id": "other-lord-kill-s1"}, {**planned[0], "tick": 401}):
        with pytest.raises(ValueError, match="clip"):
            clips.film(wolf, tmp_path / "out", match="m", clips=[clip], container_factory=no_capture)
    with pytest.raises(AssertionError, match="capture started"):  # the planned clip passes every check
        clips.film(wolf, tmp_path / "out", match="m", clips=planned, container_factory=no_capture)
    # a caller's label never reaches the manifest: the highlight's own label does
    from eval.replay import _episode
    _, _, slices = _episode(wolf, None)
    [clean] = clips.check_clips([{**planned[0], "label": "Private note 192.0.2.3", "extra": 1}], "m", slices, [ours])
    assert clean["label"] == "lord_kill" and "extra" not in clean


def test_manifest_entries_are_built_from_checked_fields(tmp_path):
    from eval.clips import manifest_clip
    clip = {**mark("breach", 3, 600), "id": "m-breach-s3", "from_tick": 380, "to_tick": 660, "secret": str(tmp_path / "x"), "players": [2]}
    media = tmp_path / "m-breach-s3.clip.mp4"
    media.write_bytes(b"x" * 10)
    (tmp_path / "m-breach-s3.clip.png").write_bytes(b"p")
    entry = manifest_clip("m", clip, (1, 6), {"mp4": (media, {"codec": "h264", "width": 640, "height": 360, "duration": 5.0,
                                                                "start": 1.7e9, "path": str(tmp_path / "x")})}, tmp_path / "m-breach-s3.clip.png")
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


def telemetry(path, orders=((["set_tax", [0], True],), (["set_tax", [1], True],)), slices=None):
    rows = [{"slice": i, "tick": None, "issued": [list(o) for o in issued], "units": [], "b2": [], "walls2": []}
            for i, issued in zip(slices if slices is not None else range(len(orders)), orders)]
    path.write_text("".join(json.dumps(r) + "\n" for r in [*rows, {"match_over": None}]))
    return path


def test_telemetry_beside_an_episode_must_be_its_own(tmp_path):
    """Astra delta: Wolf's episode beside Saladin's telemetry planned Saladin's breach for the Wolf film."""
    from eval.clips import check_telemetry as check, plan_episode
    from eval.verify import read_log
    check_telemetry = lambda path, entries: check(read_log(path), entries)  # noqa: E731
    wolf = episode(tmp_path / "m.episode.jsonl")
    telemetry(tmp_path / "m.jsonl")
    assert plan_episode(wolf, match="m") == []  # its own telemetry
    entries = read_log(wolf)
    for name, kw in {"other orders": dict(orders=((["set_tax", [0], True],), (["set_tax", [7], True],))),
                     "other command": dict(orders=((["set_tax", [0], True],), (["build", [1], True],))),
                     "missing order": dict(orders=((["set_tax", [0], True],), ())),
                     "short": dict(orders=((["set_tax", [0], True],),)),
                     "duplicate slice": dict(slices=(0, 0)), "extra slice": dict(slices=(0, 5)),
                     "bool slice": dict(slices=(False, True)), "float slice": dict(slices=(0.0, 1.0)),
                     "malformed": dict(orders=((["set_tax", [0], True],), ("set_tax",)))}.items():
        with pytest.raises(ValueError, match="telemetry"):
            check_telemetry(telemetry(tmp_path / f"{name}.jsonl", **kw), entries)
    telemetry(tmp_path / "m.jsonl", orders=((["set_tax", [0], True],), (["set_tax", [7], True],)))
    with pytest.raises(ValueError, match="orders are not this episode's"):
        plan_episode(wolf, match="m")
    # the real sh-q17 shapes: positional arguments in another order than the log's names, long id lists abbreviated
    ids = list(range(10, 32))
    long = episode(tmp_path / "long.episode.jsonl")
    rows = read_log(long)
    rows[1]["cmd"], rows[1]["args"] = "recruit", {"count": 1, "unit": "slinger"}
    rows[4]["cmd"], rows[4]["args"] = "attack", {"target_id": 5, "unit_ids": ids}
    long.write_text("".join(json.dumps(r) + "\n" for r in rows))
    check_telemetry(telemetry(tmp_path / "long.jsonl", orders=((["recruit", ["slinger", 1], True],),
                                                               (["attack", ["22ids:[10, 11, 12]..", 5], True],))), read_log(long))
    with pytest.raises(ValueError, match="orders are not this episode's"):
        check_telemetry(telemetry(tmp_path / "long2.jsonl", orders=((["recruit", ["slinger", 2], True],),
                                                                    (["attack", ["22ids:[10, 11, 12]..", 5], True],))), read_log(long))


def test_telemetry_orders_match_by_parameter_and_ticks_must_agree(tmp_path):
    """Astra delta 2: a granary's x and y swapped, and every tick off by 999, still paired (sorted argument values)."""
    from eval.clips import check_telemetry
    from eval.verify import read_log
    ep = episode(tmp_path / "m.episode.jsonl")
    rows = read_log(ep)
    rows[1]["cmd"], rows[1]["args"] = "build", {"building": "granary", "x": 205, "y": 164}
    ep.write_text("".join(json.dumps(r) + "\n" for r in rows))
    entries = read_log(ep)
    ok = ((["build", ["granary", 205, 164], True],), (["set_tax", [1], True],))
    check_telemetry(read_log(telemetry(tmp_path / "ok.jsonl", orders=ok)), entries)
    swapped = ((["build", ["granary", 164, 205], True],), (["set_tax", [1], True],))
    with pytest.raises(ValueError, match="orders are not this episode's"):
        check_telemetry(read_log(telemetry(tmp_path / "swap.jsonl", orders=swapped)), entries)
    for tick in (999, "200", 400):  # slice 0 is signed at tick 200; a null tick (sh-q17's) says nothing
        bad = read_log(telemetry(tmp_path / "t.jsonl", orders=ok))
        bad[0]["tick"] = tick
        with pytest.raises(ValueError, match="signed tick"):
            check_telemetry(bad, entries)
    good = read_log(telemetry(tmp_path / "t.jsonl", orders=ok))
    good[0]["tick"] = 200
    check_telemetry(good, entries)


def test_telemetry_snapshot_lists_must_be_present(tmp_path):
    """Astra delta 3: Wolf s2 without units at S10 planned "P1 lord killed"; Saladin s1 without walls2 at S10 planned a
    49-tile breach. An absent list read as an empty world."""
    from eval.clips import check_telemetry, plan_episode
    from eval.verify import read_log
    ep = episode(tmp_path / "m.episode.jsonl")
    entries = read_log(ep)
    rows = read_log(telemetry(tmp_path / "m.jsonl"))
    check_telemetry(rows, entries)  # empty lists are genuine: nothing seen; the match_over footer needs none
    for field in ("units", "b2", "walls2"):
        for value in ("absent", None, {}):
            bad = [dict(r) for r in rows]
            if value == "absent":
                del bad[1][field]
            else:
                bad[1][field] = value
            with pytest.raises(ValueError, match="must each be a list"):
                check_telemetry(bad, entries)
            (tmp_path / "m.jsonl").write_text("".join(json.dumps(r) + "\n" for r in bad))
            with pytest.raises(ValueError, match="must each be a list"):
                plan_episode(ep, match="m")


def test_telemetry_slices_must_come_in_signed_order(tmp_path):
    """Astra delta 4: the same snapshots in file order 0, 2, 1 projected S2 onto S1's wall set and planned a breach."""
    from eval.clips import check_telemetry, plan_episode
    from eval.verify import read_log
    three = dict(ticks=(200, 400, 600), fingerprints=(F0, F1, OTHER))
    ep = episode(tmp_path / "m.episode.jsonl", **three)
    orders = tuple((["set_tax", [i], True],) for i in range(3))
    check_telemetry(read_log(telemetry(tmp_path / "m.jsonl", orders=orders)), read_log(ep))
    swapped = telemetry(tmp_path / "m.jsonl", orders=(orders[0], orders[2], orders[1]), slices=(0, 2, 1))
    with pytest.raises(ValueError, match="in order"):
        check_telemetry(read_log(swapped), read_log(ep))
    with pytest.raises(ValueError, match="in order"):
        plan_episode(ep, match="m")


def test_an_unusable_capture_falls_back_to_telemetry(tmp_path):
    """Astra delta 4: an empty, truncated or malformed sidecar capture stopped the plan instead of falling back."""
    from eval.clips import plan_episode
    ep = episode(tmp_path / "m.episode.jsonl")
    telemetry(tmp_path / "m.jsonl", orders=((["set_tax", [0], True],), (["set_tax", [1], True],)))
    baseline = plan_episode(ep, match="m")
    cap = tmp_path / "m.replay.jsonl"
    complete = replay_rows(cap).read_text().splitlines()
    future = json.dumps({**json.loads(complete[0]), "format": 999})
    for text in ("", '{"kind":', "\n".join([future, *complete[1:]]) + "\n"):
        cap.write_text(text)
        assert plan_episode(ep, match="m") == baseline


LORD = [[[9, 2, "lord", 3, 4, hp]] for hp in (10000, 9850, 9700)]  # three hits of 1.5%, each under the 2% threshold


def test_a_dropped_frame_is_a_missing_slice(tmp_path):
    """Astra delta 2: the middle frame marked dropped passed the raw check, the projection removed it, and slices 0
    and 2 were diffed as consecutive: a 3% lord hit that never happened in one slice."""
    from eval.clips import plan_episode
    three = dict(ticks=(200, 400, 600), fingerprints=(F0, F1, OTHER))
    ep = episode(tmp_path / "m.episode.jsonl", **three)
    assert plan_episode(ep, match="m", replay=replay_rows(tmp_path / "all.replay.jsonl", units=LORD, **three)) == []
    for kind in ("dropped", "capture_end"):
        rows = replay_rows(tmp_path / f"{kind}.replay.jsonl", units=LORD, kinds=("frame", kind, "frame"), **three)
        with pytest.raises(ValueError, match="replay rows"):
            plan_episode(ep, match="m", replay=rows)


def test_a_capture_beside_the_episode_is_used_only_when_complete(tmp_path):
    """Astra delta 3: the sidecar capture skipped the explicit rows' check, so a queue_full marker (no tick, no
    fingerprint) or an unmatched middle frame left slices 0 and 2 diffed as one: a false 3% lord hit."""
    from eval.clips import plan_episode
    three = dict(ticks=(200, 400, 600), fingerprints=(F0, F1, OTHER))
    ep = episode(tmp_path / "m.episode.jsonl", **three)
    cap = tmp_path / "m.replay.jsonl"
    replay_rows(cap, units=[[[9, 2, "lord", 3, 4, hp]] for hp in (10000, 5000, 1000)], **three)
    assert [c["id"] for c in plan_episode(ep, match="m")] == ["m-lord-damage-s1"]  # a complete capture is used
    def middle(change):
        rows = [json.loads(line) for line in replay_rows(cap, units=LORD, **three).read_text().splitlines()]
        rows[2] = change(rows[2])
        cap.write_text("".join(json.dumps(r) + "\n" for r in rows))
    for change in (lambda f: {"kind": "dropped", "slice": 1, "reason": "queue_full"},  # bridge.replay_capture's marker
                   lambda f: {**f, "fingerprint": "3" * 64}, lambda f: {**f, "units": None},
                   lambda f: {k: v for k, v in f.items() if k != "units"}):
        middle(change)
        assert plan_episode(ep, match="m") == []  # falls back to the episode alone: no snapshots, no false hit


def test_a_frame_without_its_snapshot_is_refused(tmp_path):
    """Astra delta 3: a matched middle frame with units null passed, and the lord's last known HP survived the gap."""
    from eval.clips import plan_episode
    three = dict(ticks=(200, 400, 600), fingerprints=(F0, F1, OTHER))
    ep = episode(tmp_path / "m.episode.jsonl", **three)
    for name, units in (("null", [LORD[0], None, LORD[2]]), ("first null", [None, LORD[1], LORD[2]])):
        with pytest.raises(ValueError, match="units on some slices only"):
            plan_episode(ep, match="m", replay=replay_rows(tmp_path / f"{name}.replay.jsonl", units=units, **three))
    assert plan_episode(ep, match="m", replay=replay_rows(tmp_path / "none.replay.jsonl", **three)) == []  # none at all


def test_rows_are_checked_again_after_projection(tmp_path, monkeypatch):
    import eval.clips as clips
    three = dict(ticks=(200, 400, 600), fingerprints=(F0, F1, OTHER))
    ep = episode(tmp_path / "m.episode.jsonl", **three)
    rows = replay_rows(tmp_path / "m.replay.jsonl", units=LORD, **three)
    real = clips._load
    monkeypatch.setattr(clips, "_load", lambda source: [r for r in real(source) if r.get("slice") != 1])
    with pytest.raises(ValueError, match="after projection"):
        clips.plan_episode(ep, match="m", replay=rows)


def test_replay_rows_are_read_once_and_the_checked_rows_are_used(tmp_path, monkeypatch):
    """Astra delta 2: the file was validated, then reopened for projection, so other bytes could be planned."""
    import eval.clips as clips
    three = dict(ticks=(200, 400, 600), fingerprints=(F0, F1, OTHER))
    ep = episode(tmp_path / "m.episode.jsonl", **three)
    rows = replay_rows(tmp_path / "m.replay.jsonl", units=LORD, **three)
    hit = [[[9, 2, "lord", 3, 4, hp]] for hp in (10000, 5000, 1000)]
    real = clips.read_log

    def read_then_swap(path):
        out = real(path)
        if Path(path) == rows:
            replay_rows(tmp_path / "m.replay.jsonl", units=hit, **three)
        return out
    monkeypatch.setattr(clips, "read_log", read_then_swap)
    assert clips.plan_episode(ep, match="m", replay=rows) == []


def test_film_output_must_not_pass_through_a_symlink(tmp_path, monkeypatch):
    """Astra delta: out/m.clips.json linked to a file outside made the manifest overwrite it."""
    import eval.clips as clips
    wolf = episode(tmp_path / "w.episode.jsonl")
    monkeypatch.setattr(clips, "highlights", lambda rows: [mark("lord_kill", 1, 400, x=3, y=4)])
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("outside")
    for name in ("m.clips.json", "m-lord-kill-s1.clip.mp4", "m-lord-kill-s1.clip.png", "m-lord-kill-s1.clip.mkv"):
        out = tmp_path / f"out-{name}"
        out.mkdir()
        (out / name).symlink_to(sentinel)
        with pytest.raises(ValueError, match="symlink"):
            clips.film(wolf, out, match="m", container_factory=no_capture)
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "linked").symlink_to(real)
    for out in (tmp_path / "linked", tmp_path / "linked" / "deeper"):  # the destination is, or passes through, a link
        with pytest.raises(ValueError, match="symlink"):
            clips.film(wolf, out, match="m", container_factory=no_capture)
    assert sentinel.read_text() == "outside" and not any(real.iterdir())
    checkout = tmp_path / "older-checkout"  # a sibling worktree of a revision without eval/clips.py
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n")
    with pytest.raises(ValueError, match="inside a checkout"):
        clips.output_dir(checkout / "out")


def stub_film(monkeypatch, wolf, out, order, x=3, media=b"media"):
    """Film with the real checks, comparator stand-in, manifest builder and file operations; no game or ffmpeg."""
    from types import SimpleNamespace
    import eval.clips as clips
    from bridge import memory
    monkeypatch.setattr(clips, "highlights", lambda rows: [mark("lord_kill", 1, 400, x=x, y=4)])

    class Container:
        name, log_key = "c", b"k"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def logs(self, folder):
            (Path(folder) / "episode-1.jsonl").write_text(wolf.read_text())

    class Recorder:
        def __init__(self, pid, path, fps, offset, region):
            self.path, self.samples = path, [(0.0, 0), (1.0, 400)]
            path.write_bytes(b"raw")

        def close(self):
            pass

    def encode(raw, spans, files, poster, **kw):
        for path in (*files.values(), poster):
            assert path.parent != out  # written in the private scratch directory, never at the published name
            with open(path, "xb") as f:
                f.write(media)
        return [0.0, 5.0]
    monkeypatch.setattr(clips, "game_pid", lambda name: "1")
    monkeypatch.setattr(memory, "i32", lambda pid, address: 0)
    monkeypatch.setattr(clips, "Camera", lambda pid, center: SimpleNamespace(aim=lambda x, y: (0, 0)))
    monkeypatch.setattr(clips, "Recorder", Recorder)
    monkeypatch.setattr(clips, "_play_slices", lambda entries, start, slices, container, cb: [cb(s, None) for s in slices])
    monkeypatch.setattr(clips, "compare", lambda *a: "REPLAY-SAME")
    monkeypatch.setattr(clips, "grabbed", lambda raw, spans: 60)
    monkeypatch.setattr(clips, "encode", encode)
    monkeypatch.setattr(clips, "probe", lambda path: {"width": 960, "height": 540, "codec": "h264", "duration": 5.0, "start": 0})
    real_publish = clips.publish
    monkeypatch.setattr(clips, "publish", lambda scratch, out_dir, name: (order.append(name), real_publish(scratch, out_dir, name)))
    return lambda **kw: clips.film(wolf, out, match="m", container_factory=lambda *a, **k: Container(), log=lambda *a: None, **kw)


def test_film_publishes_finished_files_by_rename_manifest_last(tmp_path, monkeypatch):
    import eval.clips as clips
    wolf = episode(tmp_path / "w.episode.jsonl")
    out, sentinel, order = tmp_path / "out", tmp_path / "sentinel", []
    sentinel.write_text("outside")
    film = stub_film(monkeypatch, wolf, out, order)
    encode = clips.encode
    manifest = film()
    assert order == ["m-lord-kill-s1.clip.mp4", "m-lord-kill-s1.clip.png", "m.clips.json"]
    assert sorted(p.name for p in out.iterdir()) == sorted(order)  # the scratch directory is gone
    assert json.loads((out / "m.clips.json").read_text()) == manifest and manifest["clips"][0]["x"] == 3
    # a link that appears at a published name while filming is refused, not written through
    monkeypatch.setattr(clips, "encode", lambda raw, spans, files, poster, **kw: (
        encode(raw, spans, files, poster), (out / "m-lord-kill-s1.clip.png").unlink(),
        (out / "m-lord-kill-s1.clip.png").symlink_to(sentinel))[0])
    with pytest.raises(ValueError, match="symlink"):
        film(replace=True)
    assert sentinel.read_text() == "outside"


def test_a_failed_refilm_leaves_no_report_beside_changed_footage(tmp_path, monkeypatch):
    """Astra delta 2: a rerun whose poster rename failed left the old authenticated manifest beside the new video."""
    import eval.clips as clips
    wolf = episode(tmp_path / "w.episode.jsonl")
    out, order = tmp_path / "out", []
    stub_film(monkeypatch, wolf, out, order)()
    old = json.loads((out / "m.clips.json").read_text())
    assert old["replay"]["authenticated"] is True and old["clips"][0]["x"] == 3
    (out / "keep.txt").write_text("another match's file")
    for name in ("m.clips.json", "m-lord-kill-s1.clip.png"):  # any published name of this stem blocks a plain rerun
        held = tmp_path / f"held-{name}"
        held.mkdir()
        (held / name).write_text("old")
        with pytest.raises(ValueError, match="--replace"):
            clips.film(wolf, held, match="m", container_factory=no_capture)
        assert (held / name).read_text() == "old"
    other = tmp_path / "other-stem"  # a longer stem sharing the prefix is not ours
    other.mkdir()
    (other / "m-x-lord-kill-s1.clip.mp4").write_text("theirs")
    with pytest.raises(AssertionError, match="capture started"):
        clips.film(wolf, other, match="m", container_factory=no_capture)
    film = stub_film(monkeypatch, wolf, out, order := [], x=5, media=b"new media")
    real_publish = clips.publish

    def fail_on_poster(scratch, out_dir, name):
        if name.endswith(".png"):
            raise IsADirectoryError(name)
        return real_publish(scratch, out_dir, name)
    monkeypatch.setattr(clips, "publish", fail_on_poster)
    with pytest.raises(IsADirectoryError):
        film(replace=True)
    assert (out / "m-lord-kill-s1.clip.mp4").read_bytes() == b"new media"  # the first rename happened
    assert not (out / "m.clips.json").exists()  # and no report describes it
    assert (out / "keep.txt").read_text() == "another match's file"
