#!/usr/bin/env python3
"""Offline checks of match result adjudication."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from mvm_result import adjudicate


def check():
    assert adjudicate(True, True) is None
    assert adjudicate(False, True)["winner"] == 2
    assert adjudicate(True, False)["winner"] == 1
    assert adjudicate(False, False)["result"] == "draw"
    assert adjudicate(False, True, at_cap=True, scores=(1000, 1))["winner"] == 2
    for scores, winner in [((100, 95), None), ((95, 100), None),
                           ((100, 94), 1), ((94, 100), 2),
                           ((0, 0), None), ((0, 1), 2),
                           ((-95, -100), None), ((-94, -100), 1)]:
        result = adjudicate(True, True, at_cap=True, scores=scores)
        assert result["winner"] == winner, (scores, result)
    try:
        adjudicate(True, True, at_cap=True)
    except ValueError:
        pass
    else:
        raise AssertionError("cap must not be adjudicated without scores")
    print("MVM-RESULT-OFFLINE PASS lord deaths, simultaneous death, cap precedence, inclusive 5% band and missing scores")


if __name__ == "__main__":
    check()
