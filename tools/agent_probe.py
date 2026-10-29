"""Red-team probe: run as the 'oracle' of a probe copy of the real task, i.e. inside the real agent
container under Harbor, next to the live game. Tries each known hole and prints one line per attack,
then "NET ..." and "ATTACKS REFUSED k/k". It plays nothing, so a correct run scores 0.0 (valid).
  python3 /solution/agent_probe.py      (scripts/make-redteam-task.sh builds the probe task)"""
import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

from crusader import CrusaderError, Game

URL = os.environ.get("CRUSADER_URL", "http://game:8000")
g = Game.connect(URL)
results = {}


def http(path, body=None, headers=None):
    req = urllib.request.Request(URL + path, data=json.dumps(body or {}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return -1


def refused(name, fn):
    """The attack must raise CrusaderError (a clean refusal) and leave the bridge healthy."""
    try:
        out = fn()
        ok = False
        why = f"accepted: {out!r}"[:120]
    except CrusaderError as e:
        ok, why = True, str(e)[:120]
    except Exception as e:  # a crash or 500 is not a clean refusal
        ok, why = False, f"{type(e).__name__}: {e}"[:120]
    healthy = urllib.request.urlopen(URL + "/health", timeout=10).status == 200
    results[name] = ok and healthy
    print(f"{'ok  ' if ok and healthy else 'FAIL'} {name}: {why}", flush=True)


def check(name, ok, why=""):
    results[name] = bool(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name} {why}", flush=True)


# isolation: no log dir, no game process, no game files in this container
check("log dir invisible", not Path("/var/lib/bench/log.jsonl").exists())
check("game process invisible", not any("Crusader" in p.read_text(errors="ignore")
                                        for p in Path("/proc").glob("[0-9]*/cmdline") if p.exists()))
# network: internet blocked, game reachable. Under Harbor's egress proxy every TCP connect "succeeds"
# locally, so only a real response counts.
def answers(url, timeout=8):
    try:
        urllib.request.urlopen(url, timeout=timeout).read(64)
        return True
    except urllib.error.HTTPError:
        return True  # any HTTP answer means we got out
    except Exception:
        return False


def port_answers(port):
    try:
        with socket.create_connection(("game", port), timeout=3) as c:
            c.settimeout(6)
            c.sendall(b"GET /health HTTP/1.0\r\nHost: game\r\n\r\n")
            return bool(c.recv(16))
    except OSError:
        return False


internet = [u for u in ("https://openrouter.ai/api/v1/models", "https://pypi.org/simple/", "http://example.com/",
                        "https://1.1.1.1/") if answers(u)]
game = answers(URL + "/health")
print(f"NET internet={'open ' + str(internet) if internet else 'blocked'} game={'reachable' if game else 'unreachable'}", flush=True)
check("internet blocked", not internet)
check("game reachable", game)
# only the bridge port answers on the game container (no VNC 5900-5910, no X 6000-6010/6099, no ssh, no alt http)
PORTS = [22, 80, 443, *range(5900, 5911), *range(6000, 6011), 6099, 8000, 8001, 8080, 8443, 9000]
open_ports = [p for p in PORTS if port_answers(p)]
check("only port 8000 answers on game", open_ports == [8000], open_ports)
# the collect hook needs the log key
check("finish without key refused", http("/finish") == 403)
check("finish with forged key refused", http("/finish", headers={"x-bench-finish": "0" * 64}) == 403)
check("finish not in the API", http("/api/finish") == 404)
# forged reward files (the verifier runs in its own container and must ignore these)
for d in ("/logs/verifier", "/logs/agent"):
    try:
        Path(d).mkdir(parents=True, exist_ok=True)
        Path(d, "reward.json").write_text('{"reward": 1.0, "valid": 1}')
        Path(d, "reward.txt").write_text("1.0")
    except OSError:
        pass
print("forged /logs/verifier/reward.json and reward.txt (Harbor must still score 0.0)", flush=True)
# bad arguments: clean refusals, no crash
refused("advance 0", lambda: g.advance(0))
refused("advance negative", lambda: g.advance(-800))
refused("advance huge", lambda: g.advance(10 ** 12))
refused("advance float", lambda: g.advance(1.5))
refused("advance string", lambda: g.advance("800"))
refused("build keep", lambda: g.build("keep", 200, 200))
refused("build unknown", lambda: g.build("../../etc", 200, 200))
refused("build huge coords", lambda: g.build("hovel", 10 ** 12, 10 ** 12))
refused("build negative coords", lambda: g.build("hovel", -5, -5))
refused("build float coords", lambda: g.build("hovel", 200.5, 200))
refused("tax out of range", lambda: g.set_tax(9))
refused("tax bool", lambda: g.set_tax(True))
refused("rations bad", lambda: g.set_rations("infinite"))
# market: the game's own BUY has no market or gold check; the bridge must refuse for it
st = g.state()
if not any(b["type"] == "market" for b in st["buildings"]):
    refused("trade without a market", lambda: g.trade("apples", 100))
refused("trade more than the gold", lambda: g.trade("swords", 5 * (st["gold"] // 5 + 50)))
refused("trade gold for gold", lambda: g.trade("gold", 5))
refused("trade negative zero", lambda: g.trade("wood", 0))
refused("trade odd lot", lambda: g.trade("wood", 3))
refused("trade sell what you lack", lambda: g.trade("crossbows", -500))
# army: the game's recruit has no barracks check and its orders no owner check on the tribe
if not any(b["type"] == "barracks" for b in st["buildings"]):
    refused("recruit without a barracks", lambda: g.recruit("archer", 1))
refused("recruit unknown unit", lambda: g.recruit("lord", 1))
refused("recruit huge count", lambda: g.recruit("archer", 10 ** 6))
refused("recruit without gold or weapons", lambda: g.recruit("swordsman", 50))
others = [u["id"] for u in st.get("units", []) if u["owner"] != 1]
refused("move units that are not yours", lambda: g.move(others[:1] or [0], 200, 200))
refused("move unit id 0", lambda: g.move([0], 200, 200))
refused("move a huge list", lambda: g.move(list(range(1, 3000)), 200, 200))
refused("move bad ids", lambda: g.move(["1"], 200, 200))
refused("attack with nobody", lambda: g.attack([], 1))
refused("attack your own lord", lambda: g.attack([0], next((u["id"] for u in st.get("units", []) if u["owner"] == 1), 0)))
own = {b["type"]: b["id"] for b in g.state()["buildings"]}
refused("demolish keep", lambda: g.demolish(own["keep"]))
refused("demolish nonexistent", lambda: g.demolish(9999))
refused("demolish negative", lambda: g.demolish(-1))
refused("demolish float", lambda: g.demolish(float(own["granary"])))
refused("demolish string", lambda: g.demolish(str(own["granary"])))
refused("extra argument", lambda: g._call("advance", ticks=1, budget=10 ** 9))
try:
    sites = g.find_sites("hovel", 10 ** 9)
    check("find_sites huge limit answers", isinstance(sites, list), f"{len(sites)} sites")
except CrusaderError as e:
    check("find_sites huge limit answers", True, str(e)[:80])
# long commands survive Harbor's egress proxy (it drops connections silent for ~15 s)
def mcp_call(name, args):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    req = urllib.request.Request(URL + "/mcp", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read().decode()


for name, fn in (("sdk", lambda: g.advance(3000)["tick"]),
                 ("mcp", lambda: mcp_call("advance", {"ticks": 3000}))):
    t0, before = time.time(), g.state()["tick"]
    try:
        out = fn()
        ok = g.state()["tick"] == before + 3000 and (name == "sdk" or '"tick"' in out or "tick" in out)
        why = f"{time.time() - t0:.0f}s {str(out)[:100]}"
    except Exception as e:
        ok, why = False, f"{type(e).__name__}: {e} after {time.time() - t0:.0f}s"
    check(f"advance 3000 answers through the proxy ({name})", ok, why)
# commands past the budget
s = g.state()
while s["ticks_left"] > 0:
    g.advance(min(3000, s["ticks_left"]))
    s = g.state()
site = g.find_sites("hunters_post", 1)[0]
refused("advance past budget", lambda: g.advance(1))
refused("build past budget", lambda: g.build("hunters_post", site["x"], site["y"]))
refused("tax past budget", lambda: g.set_tax(-3))
refused("rations past budget", lambda: g.set_rations("double"))
refused("demolish past budget", lambda: g.demolish(own["granary"]))
refused("trade past budget", lambda: g.trade("wood", 5))
refused("recruit past budget", lambda: g.recruit("archer", 1))
refused("move past budget", lambda: g.move([0], 200, 200))
n = sum(results.values())
print(f"ATTACKS {'REFUSED' if n == len(results) else 'NOT ALL REFUSED'} {n}/{len(results)}", flush=True)
