"""Run a policy script with a random pause (0..$BENCH_THINK seconds) before every game call, and with $BENCH_THINK_LONG
set, a pause of that many seconds before about 1 call in 20, as an agent thinking would:
the determinism check for paused tasks (the game must not depend on wall time while it waits).
python3 tools/sleepy.py SCRIPT"""
import os
import random
import runpy
import sys
import time

import crusader

pause, call = float(os.environ.get("BENCH_THINK", "2")), crusader.Game._call
long_pause = float(os.environ.get("BENCH_THINK_LONG", "0"))


def slow_call(self, *a, **kw):
    time.sleep(long_pause if long_pause and random.random() < 0.05 else random.uniform(0, pause))
    return call(self, *a, **kw)


crusader.Game._call = slow_call
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
