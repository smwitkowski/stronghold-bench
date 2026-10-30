#!/bin/sh
# Reproduction guard (G3b; tax task added in G5, siege task in G6, skirmish in builtin-missions): run all 15 task x policy runs on the current image (3 at a time) into /root/fast-ticks/$1 and compare each
# month-record file with the pre-change reference in /root/fast-ticks/base (fields the reference has).
out=/root/fast-ticks/$1; mkdir -p $out; cd /root/crusader-bench
run() { BENCH_SIDE=rg-$1-$2 python3 tools/real_smoke.py run $2 --task $1 --out $out/$1-$2.json; }
run econ-food-rate-real oracle & run econ-food-rate-real naive & run econ-food-rate-real nop & wait
run crisis-recovery-real oracle & run crisis-recovery-real naive & run crisis-recovery-real nop & wait
run econ-tax-floor-real oracle & run econ-tax-floor-real naive & run econ-tax-floor-real nop & wait
run defense-siege-real oracle & run defense-siege-real naive & run defense-siege-real nop & wait
run skirmish-ai-real oracle & run skirmish-ai-real naive & run skirmish-ai-real nop & wait
# Fields added after the reference (G4: bribes_paid; G5: army, enemy_army, lord_alive) are left out: every field the reference has must match,
# except seq (the entry's index in the log, which counts the bot's commands too; G6's stricter idle-peasant count makes the
# siege bots send fewer recruit orders that the game used to drop, so seq moves while every game field stays the same).
same=0
for f in /root/fast-ticks/base/*-real-*.json; do
  if python3 -c 'import json,sys; a,b=(json.load(open(p)) for p in sys.argv[1:]); sys.exit(not (len(a)==len(b) and all({k:v for k,v in r.items() if k!="seq"}=={k:n.get(k) for k in r if k!="seq"} for r,n in zip(a,b))))' $f $out/$(basename $f)
  then same=$((same+1)); else echo "DIFFERS $(basename $f)"; fi
done
echo "GUARD $([ $same = 15 ] && echo PASS || echo FAIL) $same/15 identical"
