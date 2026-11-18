"""Offline compatibility and behavior checks for the opt-in R7 wall interface."""
import ast
import json
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
import real_game
import mvm_llm_bot


def check():
    source = subprocess.check_output(["git", "show", "a67627a:tools/mvm_llm_bot.py"], cwd=ROOT, text=True)
    old = types.ModuleType("historical_mvm_llm_bot")
    old.__file__ = mvm_llm_bot.__file__
    exec(compile(source, old.__file__, "exec"), old.__dict__)
    paths = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "a67627a", "bridge/scenarios"], cwd=ROOT, text=True).splitlines()
    for path in paths:
        if not path.endswith(".json"):
            continue
        name = Path(path).stem
        try:
            expected = old.scenario_reference(name)
        except (ValueError, KeyError, TypeError):
            continue
        assert mvm_llm_bot.scenario_reference(name) == expected, name
    scenario = ROOT / "bridge/scenarios"
    v1 = json.loads((scenario / "mvm-wall-probe-v1.json").read_text())
    v2 = json.loads((scenario / "mvm-wall-probe-v2.json").read_text())
    v1["mvm"]["view_version"] = 2
    assert v2 == v1
    rendered = mvm_llm_bot.scenario_reference("mvm-wall-probe-v2")
    assert v2["mvm"]["probe_goal"] in rendered
    assert "The surviving lord wins" not in rendered

    # The character-returning expressions are the source of truth for non-building
    # terrain glyphs. MAP_CHARS supplies the building-specific characters.
    tree = ast.parse((ROOT / "bridge/real_game.py").read_text())
    terrain = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Terrain")
    char = next(n for n in terrain.body if isinstance(n, ast.FunctionDef) and n.name == "char")
    glyphs = set(real_game.MAP_CHARS.values())
    for ret in (n for n in ast.walk(char) if isinstance(n, ast.Return)):
        glyphs.update(n.value for n in ast.walk(ret.value)
                      if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) == 1)
    for glyph in glyphs:
        assert f"`{glyph}`" in rendered, repr(glyph)
    assert "#" not in real_game.MAP_CHARS.values()

    terrain = real_game.Terrain.__new__(real_game.Terrain)
    terrain.tile = lambda x, y: 0 if (x, y) == (5, 6) else None
    terrain.logic = [real_game.L_WALL]
    terrain.logic2 = [0]
    terrain.building = [0]
    terrain.unit = [0]
    assert terrain.char(5, 6, {}, view_version=2) == "#"
    assert terrain.char(5, 6, {}) == "~"
    terrain.building[0] = 10
    assert terrain.char(5, 6, {10: "gatehouse"}, view_version=2) == "#"
    terrain.building[0] = 0

    game = real_game.Game.__new__(real_game.Game)
    game._check_budget = lambda: None
    game._check_terrain = lambda: terrain
    game.wall_kinds = real_game.G5_WALL_KINDS
    game._mvm_paused = True
    game._pending = []
    game._pending_walls = []
    game.finished = game.rt_runout = game.game_over = False
    game._wall_owner = lambda i: 1

    def refusal(version):
        game.view_version = version
        try:
            game.build_wall(5, 6, 5, 6, player=1)
        except real_game.RealGameError as exc:
            return str(exc)
        raise AssertionError("wall overlap unexpectedly accepted")

    assert refusal(1) == "tile (5,6) is not free"
    assert refusal(2) == "tile (5,6) is not free: your own wall; nothing was placed"
    game._wall_owner = lambda i: 2
    assert refusal(2) == "tile (5,6) is not free: a wall; nothing was placed"
    terrain.logic[0] = real_game.L_LAND
    game._pending_walls = [("wall", [(5, 6)], 1)]
    assert refusal(2) == "tile (5,6) is taken by a wall line queued this turn; nothing was placed"
    import mvm_league
    rows = mvm_league.load_schedule(str(ROOT / "tools/schedules/r7-probe.json"))
    luna, sol = "llm:codex/gpt-6-luna", "llm:codex/gpt-6.1-sol"
    assert {(r["seed"], r["p1"], r["p2"]) for r in rows} == {
        (1, luna, "nop"), (2, "nop", luna), (3, luna, "nop"), (1, sol, "nop")}
    assert all(r["scenario"] == "mvm-wall-probe-v2" for r in rows)
    smoke = mvm_league.load_schedule(str(ROOT / "tools/schedules/r7-probe-smoke.json"))
    assert len(smoke) == 1 and (smoke[0]["seed"], smoke[0]["p1"], smoke[0]["p2"], smoke[0]["scenario"]) == (
        4, sol, "nop", "mvm-wall-probe-v2")
    print("MVM_R7_CHECK PASS")


if __name__ == "__main__":
    check()
