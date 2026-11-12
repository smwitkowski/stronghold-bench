"""Supervisor-only live check of the referee command catalog."""
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from mvm_match_smoke import TOKENS
from mvm_llm_tools_check import offline_catalog


def call(url, command, token=None, **args):
    """Return status and JSON, retaining a useful preview for non-JSON errors."""
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url + "/api/" + command, data=json.dumps(args).encode(),
                                     headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=240) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        payload = {"error": f"HTTP {status} non-JSON response: {body[:300]!r}"}
    return (400 if status == 200 and "error" in payload else status), payload


def run():
    label = "MVM-LLM-TOOLS-LIVE"
    side, container = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
    if not side or not container or side == container or {side, container} & {"sc", "rg", "peek8", "g5walls"}:
        print(f"{label} FAIL set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")
        raise SystemExit(1)
    checks = []

    def check(name, condition, detail):
        checks.append(bool(condition))
        print(f"{label} {name} {'PASS' if condition else 'FAIL'} {detail}")

    cid = None
    try:
        scenario = json.loads((Path(__file__).resolve().parents[1] / "bridge/scenarios/mvm-ltn-v3.json").read_text())
        expected = offline_catalog(scenario)[0]
        cid = subprocess.run(["docker", "run", "-d", "--name", side, "-p", "127.0.0.1::8000",
                              "-e", "SCENARIO=mvm-ltn-v3", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
                              "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                              os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
                             check=True, capture_output=True, text=True).stdout.strip()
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
        catalogs = [call(url, "commands", token) for token in TOKENS]
        for seat, (status, result) in enumerate(catalogs, 1):
            check(f"seat-{seat}-catalog", status == 200 and result.get("result") == expected,
                  f"status={status}; offline count={len(expected)}; live count="
                  f"{len(result.get('result', [])) if isinstance(result.get('result'), list) else 'invalid'}")
        names = {item["name"] for item in expected}
        read = call(url, "state", TOKENS[1])
        check("seat-2-read", "state" in names and read[0] == 200 and isinstance(read[1].get("result"), dict), str(read))
        order = call(url, "set_tax", TOKENS[1], level=0)
        check("seat-2-order", "set_tax" in names and order[0] == 200 and order[1].get("result", {}).get("queued") is True, str(order))
        absent = "advance"
        refusal = call(url, absent, TOKENS[1])
        check("absent-refused", absent not in names and refusal[0] >= 400 and bool(refusal[1].get("error")), str(refusal))
    except Exception as exc:
        check("execution", False, repr(exc))
    finally:
        if cid:
            cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
            check("cleanup", cleanup.returncode == 0, f"exit={cleanup.returncode}")
    ok = bool(checks) and all(checks)
    print(f"{label} {'PASS' if ok else 'FAIL'} {sum(checks)}/{len(checks)} assertions")
    if not ok:
        raise SystemExit(1)
