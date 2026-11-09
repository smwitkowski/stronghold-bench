#!/usr/bin/env python3
"""Verify a complete server JSONL HMAC chain without exposing its key."""
import argparse
import json
import os
from pathlib import Path
import sys

from mvm_logic import verify_chain


def verify_file(path, key):
    """Verify nonempty JSONL using the server chain format.

    A valid prefix cannot prove that a log was not truncated; retain the final
    MAC or entry count separately when completeness must be established.
    """
    with open(path, encoding="utf-8") as stream:
        entries = [json.loads(line) for line in stream]
    return bool(entries) and verify_chain(key, entries)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="complete match JSONL log")
    parser.add_argument("--key-file", type=Path, help="file containing the log key; defaults to BENCH_LOG_KEY")
    args = parser.parse_args(argv)
    try:
        key = args.key_file.read_text().strip() if args.key_file else os.environ.get("BENCH_LOG_KEY", "")
        if not key:
            parser.error("provide --key-file or BENCH_LOG_KEY")
        valid = verify_file(args.log, key.encode())
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        print(f"MVM-VERIFY FAIL: {exc}", file=sys.stderr)
        return 1
    print("MVM-VERIFY PASS" if valid else "MVM-VERIFY FAIL")
    return 0 if valid else 1


if __name__ == "__main__":
    sys.exit(main())
