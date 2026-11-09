#!/bin/sh
# Reproduction guard (G3b; sidecars are named after the guard's own directory $1 (G5b), so two guards never share one; tax task added in G5, siege task in G6, skirmish in builtin-missions): run all 15 task x policy runs on the current image (3 at a time) into a fresh
# /root/fast-ticks/$1 and compare each month-record file with the pre-change reference in /root/fast-ticks/base (fields
# the reference has), and each run's raw score (which also counts lord / siege / match events) with the task's
# calibration.json. Exits nonzero unless all 15 runs finished and matched.
out=/root/fast-ticks/$1
LADDER="skirmish-snake-real skirmish-pig-real skirmish-saladin-real"
n=$((15 + 3 * $(echo $LADDER | wc -w)))
[ -e $out ] && { echo "GUARD FAIL $out already exists"; exit 2; }
mkdir -p $out; cd /root/crusader-bench
run() { BENCH_SIDE=$(basename $out)-$1-$2 python3 tools/real_smoke.py run $2 --task $1 --out $out/$1-$2.json > $out/$1-$2.log 2>&1 || echo "RUN FAILED $1 $2"; }
# The skirmish ladder rungs (goal ladder-and-learning) joined the guard on 2026-11-05.
for t in econ-food-rate-real crisis-recovery-real econ-tax-floor-real defense-siege-real skirmish-ai-real $LADDER; do
  # GUARD_JOBS=2 (mvm-match): at most 2 games at once when other sessions' games share the droplet (limit 5)
  if [ "${GUARD_JOBS:-3}" = 2 ]; then run $t oracle & run $t naive & wait; run $t nop; else run $t oracle & run $t naive & run $t nop & wait; fi
done
# Fields added after the reference (G4: bribes_paid; G5: army, enemy_army, lord_alive) are left out: every field the reference has must match,
# except seq (the entry's index in the log, which counts the bot's commands too; G6's stricter idle-peasant count makes the
# siege bots send fewer recruit orders that the game used to drop, so seq moves while every game field stays the same).
same=0
for f in /root/fast-ticks/base/*-real-*.json; do
  name=$(basename $f .json); task=${name%-*}; policy=${name##*-}
  if python3 -c 'import json,sys; a,b=(json.load(open(p)) for p in sys.argv[1:]); sys.exit(not (len(a)==len(b) and all({k:v for k,v in r.items() if k!="seq"}=={k:n.get(k) for k in r if k!="seq"} for r,n in zip(a,b))))' $f $out/$name.json 2>/dev/null &&
     python3 -c 'import json,re,sys; raw=float(re.search(r"^RUN .* raw (\S+)", open(sys.argv[1]).read(), re.M).group(1)); sys.exit(raw != json.load(open(sys.argv[2]))[sys.argv[3]][0])' $out/$name.log tasks/$task/tests/calibration.json $policy 2>/dev/null
  then same=$((same+1)); else echo "DIFFERS $name"; fi
done
[ $same = $n ] && { echo "GUARD PASS $same/$n identical"; exit 0; }
echo "GUARD FAIL $same/$n identical"; exit 1
