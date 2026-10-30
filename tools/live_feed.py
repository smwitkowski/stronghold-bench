"""Droplet side of tools/live.py: one JSON line per event from the newest running Harbor trial, read-only.
  {"k":"trial","name":..}                       a new trial started (or the feed attached to one)
  {"k":"agent","t":"SAYS|THINKS|RUNS|GAME", ..} a completed Codex step (/logs/agent/codex.txt in the agent container)
  {"k":"bench", ..}                             a bench log record: command or month_end (/var/lib/bench/log.jsonl)
  {"k":"live", "tick":.., "gold":.., ..}        game memory read from the host every 2 s (never written)
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bridge"))
import real_game as g  # noqa: E402

lock = threading.Lock()


def emit(**o):
    with lock:
        print(json.dumps(o), flush=True)


def containers():
    names = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
    mains = [n for n in names if n.endswith("__env-main-1")]
    if not mains:
        return None
    main = mains[0]
    game = main.replace("__env-main-1", "__env-game-1")
    return main, game if game in names else None


def agent_step(it):
    k = it.get("type")
    if k == "agent_message":
        return {"t": "SAYS", "text": it.get("text", "")}
    if k == "reasoning":
        return {"t": "THINKS", "text": it.get("text", "")}
    if k == "command_execution":
        return {"t": "RUNS", "text": it.get("command", ""), "out": (it.get("aggregated_output") or "")[:1500]}
    if k == "mcp_tool_call":
        res = it.get("result") or {}
        txt = " ".join(c.get("text", "") for c in (res.get("content") or []) if isinstance(c, dict))
        return {"t": "GAME", "text": f"{it.get('tool')} {json.dumps(it.get('arguments'))}", "out": txt[:1500]}
    return None


def tail(container, path, handle, stop):
    p = subprocess.Popen(["docker", "exec", container, "tail", "-n", "+1", "-F", path], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    for line in p.stdout:
        if stop.is_set():
            break
        try:
            handle(json.loads(line))
        except (ValueError, AttributeError):
            pass
    p.kill()


def on_agent(e):
    if e.get("type") == "item.completed" and (s := agent_step(e.get("item") or {})):
        emit(k="agent", **s)


def on_bench(e):
    if e.get("kind") == "start":
        emit(k="bench", kind="start", start_game_tick=e.get("start_game_tick", 0))
    elif e.get("kind") == "command":
        emit(k="bench", kind="command", cmd=e["cmd"], args=e.get("args"), ok=e.get("ok"), error=e.get("error"), tick=e.get("tick"))
    elif e.get("type") == "month_end":
        emit(k="bench", kind="month", **{x: e.get(x) for x in ("month", "tick", "gold", "popularity", "population", "tax",
                                                                "tax_receipts", "food_stock", "army")})


def live(game, stop):
    cid = subprocess.run(["docker", "inspect", "-f", "{{.Id}}", game], capture_output=True, text=True).stdout.strip()
    os.environ["BENCH_CONTAINER_ID"] = cid
    while not stop.is_set():
        try:
            st = g.read_state(g.game_pid())
            emit(k="live", tick=st["tick"], gold=st["stock"]["gold"], popularity=st["popularity"], population=st["population"],
                 housing=st["housing"], paused=st["paused"])
        except Exception:  # game booting or gone
            pass
        time.sleep(2)


current, stop = None, threading.Event()
while True:
    c = containers()
    if c and c[1] and c[0] != current:
        stop.set()
        stop, current = threading.Event(), c[0]
        emit(k="trial", name=current.replace("__env-main-1", ""))
        threading.Thread(target=tail, args=(c[0], "/logs/agent/codex.txt", on_agent, stop), daemon=True).start()
        threading.Thread(target=tail, args=(c[1], "/var/lib/bench/log.jsonl", on_bench, stop), daemon=True).start()
        threading.Thread(target=live, args=(c[1], stop), daemon=True).start()
    time.sleep(5)
