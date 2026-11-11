#!/usr/bin/env python3
"""Offline checks for the castle2 league policy and its results table."""
import argparse
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check_registration():
    tree = ast.parse((ROOT / "tools/mvm_league.py").read_text())
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ("POLICY_NAMES", "EXTRA_POLICIES"):
                    values[target.id] = ast.literal_eval(node.value)
    return "castle2" in values.get("EXTRA_POLICIES", ()) and "castle2" not in values.get("POLICY_NAMES", ())


def check_doc(results, doc):
    rows = [json.loads(line) for line in Path(results).read_text().splitlines() if line.strip()]
    if len(rows) != 6 or any("error" in r or {r.get("p1"), r.get("p2")} != {"castle2", "rush"} for r in rows):
        return False
    if {(r.get("seed"), r.get("p1"), r.get("p2")) for r in rows} != {
        (seed, p1, p2) for seed in (1, 2, 3) for p1, p2 in (("castle2", "rush"), ("rush", "castle2"))
    }:
        return False
    text = Path(doc).read_text()
    section = text.split("## Castle2 vs rush", 1)[1].split("\n## ", 1)[0]
    table = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in section.splitlines() if line.startswith("| ")]
    head = table[0]
    body = [row for row in table[1:] if not set(row[0]) <= set("-: ")]
    fields = ("seed", "p1", "p2", "winner", "reason", "ticks", "ring_closed")
    def expected(row):
        seat = "1" if row["p1"] == "castle2" else "2"
        return tuple(str(row[k]) for k in fields[:-1]) + (str(row["orders"][seat]["ring_closed"]),)
    want = sorted(expected(row) for row in rows)
    got = sorted(tuple(row[head.index(k)] for k in fields) for row in body)
    ok = len(want) == 6 and want == got
    if not ok:
        print("results", want)
        print("doc    ", got)
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--castle2-doc", nargs=2, metavar=("RESULTS", "DOC"))
    args = parser.parse_args()
    try:
        ok = check_doc(*args.castle2_doc) if args.castle2_doc else check_registration()
    except (OSError, ValueError, KeyError, IndexError, SyntaxError) as exc:
        print("FAIL", exc)
        ok = False
    print("CASTLE2-DOC" if args.castle2_doc else "MVM-SIEGE-CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
