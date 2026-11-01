#!/bin/sh
# One Codex sweep round on the droplet with the ChatGPT login, which the caller copied to /root/.codex-bench/auth.json
# (ssh stdin, 0700 dir). Each argument after the output dir is one lane: tools/compare.py run arguments in one string,
# and lanes run side by side (games at once = the sum of their --concurrent). The login is deleted once every lane has
# ended, however the round ends, and the output dir is then scanned for any copy of it. Run detached:
#   nohup sh scripts/sweep.sh /root/sweep/r0 "--models a b --efforts medium --k 2" "--tasks skirmish-ai-real ..." &
cd "$(dirname "$0")/.."
out=$1; shift
trap 'rm -rf /root/.codex-bench' EXIT INT TERM
mkdir -p "$out"
i=0
for lane in "$@"; do
  i=$((i + 1))
  # shellcheck disable=SC2086  # lane args are words without spaces (model names, tasks, numbers)
  CODEX_AUTH_JSON_PATH=/root/.codex-bench/auth.json python3 tools/compare.py run --agent codex --tasks econ-food-rate-real --out "$out" $lane \
    > "$out/sweep-$i.log" 2>&1 &
  [ $# -gt $i ] && sleep 120  # lanes started in the same second timed out agent setup (round 1)
done
wait
rm -rf /root/.codex-bench
leaks=$( (find "$out" -name auth.json; grep -rl refresh_token "$out" 2>/dev/null) | sort -u)
[ -n "$leaks" ] && echo "LOGIN COPIES FOUND (remove before sharing): $leaks" >> "$out/sweep.log"
echo "SWEEP DONE $(date)" >> "$out/sweep.log"
