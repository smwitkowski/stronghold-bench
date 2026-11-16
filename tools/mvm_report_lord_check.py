"""Regression for transient missing-lord frames and terminal disappearance."""
from mvm_report import facts


def main():
    lord1 = [1, "lord", 1, 0, 0, 100]
    lord2 = [2, "lord", 2, 50, 0, 100]
    tel = {"meta": {"p1": "a", "p2": "b", "winner": None, "reason": "end", "ticks": 40},
           "buildings": [[0, [[1, "keep", 1, 0, 0], [2, "keep", 2, 50, 0]]]],
           "frames": [[0, [lord1, lord2]], [10, [lord2]],
                      [20, [[1, "lord", 1, 0, 0, 80], lord2]],
                      [30, [lord2]], [40, [lord2]]]}
    result = facts(tel, [])
    assert result["series"]["lord"][1] == [100, 100, 80, 0, 0]
    assert result["seats"][1]["lord_first_hit"] == 20
    assert result["seats"][1]["lord_below_half"] == 30
    assert any(m[0] == 20 and "first damage" in m[2] for m in result["moments"])
    print("REPORT-LORD CHECK PASS")


if __name__ == "__main__":
    main()
