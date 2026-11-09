"""Independent signed-log and offline LLM dry-run smoke checks."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from mvm_match_smoke import TOKENS, call
from mvm_verify import verify_file


def run(name):
    checks = []

    def check(label, ok, detail):
        checks.append(bool(ok))
        print(f"{label} {'PASS' if ok else 'FAIL'} {detail}", flush=True)

    if name == "mvm-llm-dry":
        # Block urllib at the actual entry point; run in a separate process so
        # accidental network use fails even if credentials are present.
        code = ("import sys, urllib.request; "
                "urllib.request.urlopen=lambda *a, **k: (_ for _ in ()).throw(RuntimeError('network forbidden')); "
                "sys.argv=['mvm_llm.py','--dry-run']; "
                "import mvm_llm; mvm_llm.main()")
        env = {k: v for k, v in os.environ.items() if not k.startswith("MVM_") and not k.startswith("BENCH_P")}
        proc = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parent,
                              env=env, capture_output=True, text=True)
        check("DRY-RUN", proc.returncode == 0 and "MVM-LLM-DRY PASS" in proc.stdout,
              f"exit={proc.returncode}, output={proc.stdout.strip()}, error={proc.stderr.strip()}; counterfactual network access raises")
    elif name == "mvm-log":
        side, container = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
        if not side or not container or side == container or {side, container} & {"sc", "rg", "peek8", "g5walls"}:
            check("CONTAINER-NAMES", False, "set distinct BENCH_SIDE and CRUSADER_CONTAINER; reserved names forbidden")
        else:
            cid = None
            try:
                existing = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], check=True,
                                          capture_output=True, text=True).stdout.splitlines()
                if side in existing:
                    raise RuntimeError(f"container name {side!r} is already in use")
                cid = subprocess.run(["docker", "run", "-d", "--name", side, "-p", "127.0.0.1::8000",
                    "-e", "SCENARIO=mvm-rush-v1", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
                    "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                    os.environ.get("BENCH_IMAGE", "crusader-base:1.41")], check=True,
                    capture_output=True, text=True).stdout.strip()
                if not cid:
                    raise RuntimeError("docker did not return a container ID")
                port = subprocess.run(["docker", "port", cid, "8000"], check=True,
                                      capture_output=True, text=True).stdout.split()[0]
                url = "http://" + port
                deadline = time.monotonic() + 240
                while True:
                    try:
                        with urllib.request.urlopen(url + "/health", timeout=2):
                            break
                    except (OSError, urllib.error.URLError):
                        if time.monotonic() >= deadline:
                            raise RuntimeError("bridge health did not start within 240s")
                        time.sleep(1)
                queued = [call(url, "set_tax", token, level=level)
                          for token, level in zip(TOKENS, (0, 1))]
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    turns = list(pool.map(lambda token: call(url, "end_turn", token), TOKENS))
                check("LOG-LIVE-TURN", all(q[0] == 200 for q in queued) and all(t[0] == 200 for t in turns),
                      f"queue_status={[q[0] for q in queued]} turn_status={[t[0] for t in turns]}; counterfactual no accepted command or completed slice")
                raw = subprocess.run(["docker", "exec", cid, "cat", "/var/lib/bench/log.jsonl"], check=True,
                                     capture_output=True, text=True).stdout
                entries = [json.loads(line) for line in raw.splitlines() if line.strip()]
                check("LOG-CONTENT", any(e.get("kind") == "slice" for e in entries) and
                      any(e.get("kind") == "command" and e.get("player") == 1 for e in entries),
                      f"entries={len(entries)} kinds={[e.get('kind') for e in entries]}; counterfactual start-only chain")
                from mvm_logic import transcript
                commands = [e for e in entries if e.get("kind") == "command" and e.get("slice") == 0]
                ends = [e for e in entries if e.get("kind") == "end_turn" and e.get("slice") == 0]
                check("LOG-QUEUE-ORDER", all(any(e.get("player") == p and e.get("queue_order") == 0
                                                   and e.get("cmd") == "set_tax" for e in commands)
                                             for p in (1, 2)),
                      "both first queued commands record queue_order=0; counterfactual missing or incorrect order")
                check("LOG-THINK-TIME", all(any(e.get("player") == p and
                                                type(e.get("think_time")) in (int, float) and
                                                e["think_time"] >= 0 for e in ends) for p in (1, 2)),
                      "each player's end_turn has a nonnegative think time; counterfactual missing player or timing")
                for player in (1, 2):
                    view = transcript(entries, player)
                    own_command = any(e.get("kind") == "command" and e.get("player") == player
                                      and e.get("cmd") == "set_tax" for e in view)
                    own_end = any(e.get("kind") == "end_turn" and e.get("player") == player
                                  and "think_time" in e for e in view)
                    no_private = all(e.get("player") != 3 - player and "mac" not in e and "prev" not in e
                                     for e in view)
                    check(f"LOG-TRANSCRIPT-P{player}", own_command and own_end and no_private,
                          f"own_command={own_command} own_end={own_end} no_opponent_or_chain={no_private}; counterfactual opponent data leaks")
                with tempfile.TemporaryDirectory() as temp:
                    path = Path(temp) / "match.jsonl"
                    path.write_text(raw)
                    check("LOG-VERIFY", verify_file(path, b"smoke-key"),
                          "live JSONL verifies using match key; counterfactual wrong MAC")
                    entries[-1]["tick"] = entries[-1].get("tick", 0) + 1
                    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
                    check("LOG-TAMPER", not verify_file(path, b"smoke-key"),
                          "modified final entry rejected; counterfactual changed content accepted")
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, RuntimeError) as exc:
                check("LOG-EXECUTION", False, str(exc))
            finally:
                if cid:
                    cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
                    check("LOG-CLEANUP", cleanup.returncode == 0, f"exit={cleanup.returncode}")
    else:
        raise ValueError(f"unknown check {name}")
    ok = bool(checks) and all(checks)
    print(f"{name.upper()} {'PASS' if ok else 'FAIL'} {sum(checks)}/{len(checks)} checks", flush=True)
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: mvm_match_checks.py mvm-log|mvm-llm-dry")
    run(sys.argv[1])
