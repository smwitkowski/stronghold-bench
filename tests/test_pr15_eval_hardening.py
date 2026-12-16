import json
from eval.ratings import _latest_matches
from eval.verify import refusal_summary, main


def test_latest_match_includes_last_error_and_keeps_unidentified():
    rows = [{"match_id": "x", "winner": 1}, {"winner": 2},
            {"match_id": "x", "error": "failed"}]
    assert _latest_matches(rows) == [rows[2], rows[1]]


def test_refusal_summary_and_directory_cli(tmp_path, capsys):
    rows = [{"kind": "command", "stage": "exec", "player": 1,
             "cmd": "move", "error": "blocked", "ok": False},
            {"kind": "event", "type": "order_stalled"}]
    summary = refusal_summary(rows)
    assert summary["refusals"][0]["count"] == 1
    assert summary["events"] == {"order_stalled": 1, "trade_refused": 0}
    (tmp_path / "results.jsonl").write_text(json.dumps({"match_id": "m"}) + "\n")
    (tmp_path / "m.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    main([str(tmp_path)])
    assert json.loads(capsys.readouterr().out) == summary


def test_container_allocated_port_and_cleanup(monkeypatch):
    import subprocess
    import env.container as module
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="127.0.0.1:45678\n")
    class Client:
        def health(self): pass
        def close(self): pass
    monkeypatch.setattr(module.subprocess, "run", run)
    c = module.BridgeContainer()
    c.client_factory = lambda *args: Client()
    c.start()
    assert "127.0.0.1::8000" in calls[0]
    assert c.url == "http://127.0.0.1:45678"
    c.close()
    assert calls[-1][:3] == ["docker", "rm", "-f"]
    assert c not in module._active


def test_signal_scope_restores_handlers():
    import signal
    from env.container import container_signal_scope
    signals = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    before = {sig: signal.getsignal(sig) for sig in signals}
    with container_signal_scope():
        assert all(signal.getsignal(sig) != before[sig] for sig in signals)
    assert {sig: signal.getsignal(sig) for sig in signals} == before


def test_capture_grouped_own_and_enemy_units(tmp_path, monkeypatch):
    from eval import replay_viewer as viewer
    source = tmp_path / "match.jsonl"
    source.write_text('''{"kind":"start","scenario_name":"pvp","seed":1}\n{"kind":"slice","slice":0}\n''')
    monkeypatch.setattr(viewer, "_episode", lambda path, key: (viewer.read_log(path), {"scenario_name": "pvp", "seed": 1}, []))
    state = {"units": [], "lord_hp": 30, "unit_groups": [
        {"type": "lord", "unit_ids": [1], "x": 3, "y": 4}],
        "enemy": {"units": [{"id": 2, "type": "archer", "x": 5, "y": 6}],
                  "unit_groups": [{"type": "archer", "owner": 2, "unit_ids": [3], "x": 7, "y": 8}]}}
    monkeypatch.setattr(viewer, "_play_slices", lambda entries, start, slices, container, capture: capture({"slice": 0}, {1: state}))
    class Container:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
    frames = viewer.capture_frames(source, tmp_path / "frames.jsonl", container_factory=Container)
    assert sorted(frames[1]["units"]) == [[1, 1, "lord", 3, 4, 30], [2, 2, "archer", 5, 6, None], [3, 2, "archer", 7, 8, None]]


def test_referee_outcome_health_flows_into_cap_score(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bridge import world
    from bridge.referee import MatchReferee
    from eval.cap_score import score_results
    referee = MatchReferee.__new__(MatchReferee)
    referee.game = SimpleNamespace(pid=1, tick=100, budget=100)
    referee.lord_uids = {1: 11, 2: 22}
    referee.start_health = {1: 100, 2: 200}
    referee.scenario = {"mvm": {"cap_rule": "lord_health"}}
    monkeypatch.setattr(world, "units", lambda pid: [
        {"uid": 11, "owner": 1, "hp": 75}, {"uid": 22, "owner": 2, "hp": 100}])
    monkeypatch.setattr(world, "lord_alive", lambda *args, **kwargs: True)
    outcome = referee._result()
    rows = [{"kind": "start", "tick_budget": 100},
            {"kind": "match_end", "tick": 100, "outcome": outcome}]
    (tmp_path / "m.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    result = {"match_id": "m", "p1": "a", "p2": "b", "outcome": outcome}
    (tmp_path / "results.jsonl").write_text(json.dumps(result) + "\n")
    game = score_results(tmp_path)["games"][0]
    assert game["vector"]["lord_health_margin"] == 0.25
    assert game["components"]["lord_health_margin"] == 0.25
