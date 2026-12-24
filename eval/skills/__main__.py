"""python -m eval.skills list | run | verify (see README, Skills track)."""
import argparse
import json
import sys
from pathlib import Path

from . import SpecError, commitments, heldout_commitment, load, status
from .runner import RunError, load_heldout, run, verify_dir


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m eval.skills", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="each challenge with its status")
    p = sub.add_parser("run", help="play one challenge variant with one policy")
    p.add_argument("--challenge", required=True)
    p.add_argument("--policy", required=True, help="scripted:positive, scripted:negative, scripted:<bot>, llm:<model> or repl:<model>")
    p.add_argument("--variant", default="public")
    p.add_argument("--output", required=True)
    p.add_argument("--heldout", help="the private held-out variant file (held-out variants only)")
    p.add_argument("--image", help="bridge image (default BENCH_IMAGE or crusader-base:rl-v2)")
    p.add_argument("--max-seconds", type=float, default=3600)
    p.add_argument("--budget", type=float, help="USD cap for paid llm: and repl: policies")
    p.add_argument("--prices", help="JSON {model: [input, output] USD per million tokens} (required for paid policies)")
    p.add_argument("--notebook", help="text file carried into an llm: policy's prompt (see eval.skills.practice)")
    p.add_argument("--ledger", help="spend file shared with other runs under one --budget (default OUTPUT/spend.jsonl)")
    v = sub.add_parser("verify", help="re-check every run in a directory from its signed logs")
    v.add_argument("directory")
    v.add_argument("--heldout", help="the private held-out variant file, to verify held-out runs")
    v.add_argument("--allow-legacy-count", action="store_true",
                   help="accept rows written before the runner recorded agent_end_turns, skipping that count check "
                        "(without it they fail)")
    args = parser.parse_args(argv)
    specs = load()
    if args.command == "list":
        for cid, spec in specs.items():
            print(f"{cid:9} {status(spec):15} {spec['category']:12} {spec['title']}")
        return 0
    heldout = load_heldout(args.heldout) if args.heldout else None  # raw bytes: run and verify check their SHA-256
    allowed = {digest for spec in specs.values() for digest in commitments(spec)}
    if heldout is not None and heldout_commitment(heldout) not in allowed:
        parser.error("held-out file does not match any challenge's commitment")
    if args.command == "run":
        spec = specs.get(args.challenge)
        if spec is None:
            parser.error(f"unknown challenge {args.challenge}")
        from eval.league import paid_policy
        if paid_policy(args.policy) and (args.budget is None or not args.prices):
            parser.error(f"{args.policy.partition(':')[0]}: policies are paid runs and need --budget and --prices")
        try:
            row = run(spec, args.variant, args.policy, args.output, heldout=heldout, image=args.image,
                      max_seconds=args.max_seconds, budget=args.budget,
                      prices=json.loads(args.prices) if args.prices else None, ledger=args.ledger,
                      notebook=Path(args.notebook).read_text(encoding="utf-8") if args.notebook else None)
        except (RunError, SpecError) as exc:
            parser.error(str(exc))
        print(json.dumps({k: row.get(k) for k in ("run", "status", "failure_class", "value", "passed", "score", "scored_tick")}))
        return 0 if row["status"] == "finished" else 1
    bad = 0
    for row, problems in verify_dir(args.directory, specs, heldout, args.allow_legacy_count):
        bad += bool(problems)
        legacy = " (legacy: end_turn count not recorded, check skipped)" if "agent_end_turns" not in row and not problems else ""
        print(f"{'OK  ' if not problems else 'FAIL'} {row.get('run')} {row.get('status')} pass={row.get('passed')} "
              f"value={row.get('value')}{legacy}" + "".join(f"\n     - {p}" for p in problems))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
