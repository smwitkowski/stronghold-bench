#!/bin/sh
# Reproduction guard (G3b): run all 6 task x policy runs on the current image (3 at a time) into /root/fast-ticks/$1 and compare each
# month-record file with the pre-change reference in /root/fast-ticks/base.
out=/root/fast-ticks/$1; mkdir -p $out; cd /root/crusader-bench
run() { BENCH_SIDE=rg-$1-$2 python3 tools/real_smoke.py run $2 --task $1 --out $out/$1-$2.json; }
run econ-food-rate-real oracle & run econ-food-rate-real naive & run econ-food-rate-real nop & wait
run crisis-recovery-real oracle & run crisis-recovery-real naive & run crisis-recovery-real nop & wait
same=0
for f in /root/fast-ticks/base/*-real-*.json; do
  if cmp -s $f $out/$(basename $f); then same=$((same+1)); else echo "DIFFERS $(basename $f)"; fi
done
echo "GUARD $([ $same = 6 ] && echo PASS || echo FAIL) $same/6 identical"
