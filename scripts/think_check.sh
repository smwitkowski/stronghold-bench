#!/bin/sh
# Determinism under long agent pauses: the oracle of each paused task given task with random pauses before its calls
# (BENCH_THINK, BENCH_THINK_LONG; tools/sleepy.py), compared with the reference month records and calibration raw, one
# at a time.   sh scripts/think_check.sh NAME TASK...
out=/root/fast-ticks/$1; shift; mkdir -p $out; cd /root/crusader-bench; fail=0
for t in "$@"; do
  BENCH_SIDE=think-$t python3 tools/real_smoke.py run oracle --task $t --out $out/$t-oracle.json > $out/$t-oracle.log 2>&1
  if python3 -c 'import json,sys; a,b=(json.load(open(p)) for p in sys.argv[1:3]); sys.exit(not (len(a)==len(b) and all({k:v for k,v in r.items() if k!="seq"}=={k:n.get(k) for k in r if k!="seq"} for r,n in zip(a,b))))' /root/fast-ticks/base/$t-oracle.json $out/$t-oracle.json 2>/dev/null &&
     python3 -c 'import json,re,sys; raw=float(re.search(r"^RUN .* raw (\S+)", open(sys.argv[1]).read(), re.M).group(1)); sys.exit(raw != json.load(open(sys.argv[2]))["oracle"][0])' $out/$t-oracle.log tasks/$t/tests/calibration.json
  then echo "SAME $t $(grep -o 'wall [0-9]*s' $out/$t-oracle.log)"; else echo "DIFFERS $t"; fail=1; fi
done
echo "THINK-CHECK $([ $fail = 0 ] && echo PASS || echo FAIL)"; exit $fail
