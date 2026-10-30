#!/bin/sh
# Live view of a running Codex trial on the droplet: its messages, commands and game tool calls, one line each.
#   sh tools/watch_agent.sh [trial-name-part]     (default: the newest running trial)
ssh crusader-bench "c=\$(docker ps --format '{{.Names}}' | grep -i '${1:-}.*__env-main' | head -1); echo watching \$c;
docker exec \$c tail -n +1 -f /logs/agent/codex.txt" | python3 -u -c '
import json, sys
for line in sys.stdin:
    try:
        e = json.loads(line)
    except ValueError:
        continue
    it = e.get("item") or {}
    if e.get("type") != "item.completed":
        continue
    k = it.get("type")
    if k == "agent_message":
        print("\033[1mSAYS\033[0m", it.get("text", "").strip()[:600])
    elif k == "reasoning":
        print("\033[2mTHINKS", it.get("text", "").strip()[:400], "\033[0m")
    elif k == "command_execution":
        out = (it.get("aggregated_output") or "").strip().replace("\n", " | ")
        print("\033[36mRUNS\033[0m", it.get("command", "").replace("\n", " ; ")[-300:], "\n     ->", out[:300])
    elif k == "mcp_tool_call":
        print("\033[33mGAME\033[0m", it.get("tool"), json.dumps(it.get("arguments"))[:200],
              "->", json.dumps(it.get("result"))[:200])
'
