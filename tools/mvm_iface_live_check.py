#!/usr/bin/env python3
"""Live paired wall-interface check. Run only on a supervisor-approved Docker host."""
import argparse
import os
import secrets

import mvm_league as league


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="image containing both wall-probe scenarios")
    return parser.parse_args(argv)


def passes(version, glyph, result, x, y):
    """Check the wall glyph and the executed overlapping order, not its admission."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return False
    error = result.get("error", "")
    if not isinstance(error, str):
        return False
    if version == 1:
        return glyph == "~" and error == f"tile ({x},{y}) is not free"
    if version == 2:
        return (glyph == "#" and f"({x},{y})" in error and
                "your own wall" in error.lower() and "nothing was placed" in error.lower())
    return False


def find_wall_line(rows, x0, y0, keep_x, keep_y):
    """Find a short free horizontal line near the keep in the seat's map."""
    candidates = []
    for row_index, row in enumerate(rows):
        for column in range(len(row) - 4):
            if all(cell in ".," for cell in row[column:column + 5]):
                x, y = x0 + column, y0 + row_index
                candidates.append((abs(x + 2 - keep_x) + abs(y - keep_y), x, y))
    if not candidates:
        raise RuntimeError("no five-tile free wall line near keep")
    _, x, y = min(candidates)
    return x, y


def check_version(version, launcher, image):
    handle = None
    try:
        url, tokens, handle = launcher.start(f"mvm-wall-probe-v{version}", 5,
                                               secrets.token_hex(32),
                                               dict(os.environ, BENCH_IMAGE=image))
        players = league._players(url, tokens, False)
        keep = next(b for b in players[2].state()["buildings"] if b.get("type") == "keep")
        x0, y0 = max(0, keep["x"] - 12), max(0, keep["y"] - 12)
        rows = players[2]._call("ascii_map", x0=x0, y0=y0,
                                x1=keep["x"] + 18, y1=keep["y"] + 18).splitlines()
        x, y = find_wall_line(rows, x0, y0, keep["x"], keep["y"])
        players[2].build_wall(x, y, x + 4, y, "wall")
        first = league._end(players)[2]["results"]
        if len(first) != 1 or first[0].get("ok") is not True:
            raise RuntimeError(f"initial wall failed: {first}")
        glyph = players[2]._call("ascii_map", x0=x, y0=y, x1=x, y1=y)
        players[2].build_wall(x, y, x + 4, y, "wall")
        second = league._end(players)[2]["results"]
        if len(second) != 1:
            raise RuntimeError(f"unexpected overlap results: {second}")
        ok = passes(version, glyph, second[0], x, y)
        print(f"v{version} {'PASS' if ok else 'FAIL'} glyph={glyph!r} result={second[0]!r}")
        return ok
    finally:
        if handle is not None:
            launcher.stop(handle)


def main(argv=None):
    args = parse_args(argv)
    launcher = league.DockerLauncher("mvm-iface-live")
    try:
        results = [check_version(version, launcher, args.image) for version in (1, 2)]
    except Exception as exc:
        print(f"IFACE-LIVE FAIL: {exc}")
        return 1
    ok = all(results)
    print("IFACE-LIVE PASS" if ok else "IFACE-LIVE FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
