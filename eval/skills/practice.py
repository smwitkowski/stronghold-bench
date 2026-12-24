"""Practice gain: does a model get better at a challenge by practising it?

A model plays a challenge's public variants several times. After each attempt it rewrites one small notebook, the only
thing carried to the next attempt. Held-out variants, played with an empty notebook, with its own notebook and with a
notebook from another challenge, then show what the practice was worth (python -m eval.skills run --notebook FILE).

    python -m eval.skills.practice --challenge econ-1 --policy llm:MODEL --output DIR --budget USD --prices JSON

Writes DIR/attempt-N/ (an eval.skills run directory), DIR/notebook-N.txt (the text to pass to --notebook) and
DIR/notebook-N.json (how it was made), and lists both in DIR/practice.json, for N = 1..attempts. Rerunning continues after the last notebook written, and
refuses files that do not belong to this practice. The notebook is updated from public attempts only, never from a
held-out run.
"""
import argparse
import fcntl
import hashlib
import json
import sys
import time
from pathlib import Path

from eval.verify import read_log

from . import effective_spec, evaluate, load, scored_state, variant
from .runner import RunError, check_ledger, public_ids, resolve_policy, run, slug

NOTEBOOK_CHARS = 4000
RECORD_CHARS = 60000
OUTPUT_TOKENS = 12288

INSTRUCTIONS = f"""You keep one small notebook to get better at a Stronghold Crusader challenge. You just finished an attempt.
Later you will play the same challenge again, and finally on a map, start or opponent you have not seen. You will remember nothing except this notebook.

Rewrite the whole notebook. Keep what still holds, correct what this attempt disproved, and add what it taught you: which orders worked and when, which were refused and why, what moved the score, and what to do differently. Prefer rules that carry over to other maps over coordinates that do not.

Reply with the notebook text only, at most {NOTEBOOK_CHARS} characters. Anything longer is cut off."""

SHORTEN = """That notebook has {size} characters and the limit is {limit}. Rewrite all of it within the limit: drop or merge the least useful lines and keep what to do next time.
Reply with the notebook text only."""


def _short(value, size):
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= size else text[:size] + "..."


def attempt_record(transcript, limit=RECORD_CHARS):
    """What the model did, turn by turn, from its transcript: each call and the start of its result. Over the limit,
    results are shortened further, then the middle of the match is left out."""
    rows = read_log(transcript)
    for size in (300, 120, 40):
        lines, turn = [], None
        for row in rows:
            if row["turn"] != turn:
                turn = row["turn"]
                lines.append(f"-- turn {turn}, tick {row.get('tick')}")
            results = {r["tool_call_id"]: r["result"] for r in row["tool_results"]}
            for call in row["tool_calls"]:
                result = {k: v for k, v in results.get(call["id"], {}).items() if k != "round"}
                shown = "ERROR " + _short(result["error"], 200) if "error" in result else _short(result, size)
                lines.append(f"{call['function']['name']} {_short(call['function']['arguments'], 200)} -> {shown}")
        text = "\n".join(lines)
        if len(text) <= limit:
            return text
    return text[:limit // 2] + "\n... (middle of the match left out) ...\n" + text[-limit // 2:]


def refusals(entries, seat=1, limit=40):
    """Orders that were accepted when given and refused when the turn ran, which a transcript shows only a turn later."""
    return [f"tick {e['tick']}: {e['cmd']}: {_short(e.get('error'), 200)}" for e in entries
            if e.get("kind") == "command" and e.get("player") == seat and e.get("ok") is False][:limit]


def update_messages(spec, notebook, row, record, entries):
    state = scored_state(entries)
    result = {k: row.get(k) for k in ("status", "failure_class", "passed", "score", "value")}
    result.update(gates=evaluate(spec["objective"], state)["gates"], objective=spec["objective"],
                  end_of_match={"agent": state["summary"]["1"], "opponent": state["summary"]["2"]} if state else None)
    return [{"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": "\n\n".join([
                f"Challenge {spec['id']}: {spec['brief']}",
                "Your notebook before this attempt:\n" + (notebook or "(empty)"),
                "Result of this attempt (score runs from 0 to 1; agent is you, opponent is the other side):\n" + json.dumps(result, sort_keys=True),
                "Orders refused when the turn ran:\n" + ("\n".join(refusals(entries)) or "(none)"),
                "What you did:\n" + record])}]


def ask(client, model, messages, meter, tries=3, *, context, sleep=time.sleep):
    """One billed completion; passing faults are asked again, up to `tries` requests in all, each reserved and settled on
    its own. Returns (text or None, reason)."""
    from repl.sub_llm import billing_usage
    size = len(json.dumps(messages, ensure_ascii=False).encode("utf-8"))
    reason = "no reply"
    for attempt in range(tries):
        reserved = meter.reserve(model, size + 4096, OUTPUT_TOKENS, **context)
        response = failure = None
        try:
            response = client.chat.completions.create(model=model, messages=messages, max_completion_tokens=OUTPUT_TOKENS)
        except Exception as exc:
            failure = exc
        finally:
            prompt, completion, billing = billing_usage(response, reserved, failure)
            meter.record_actual(model, prompt, completion, **billing, **context)
        if failure is None:
            choice = response.choices[0] if getattr(response, "choices", None) else None
            text = (getattr(getattr(choice, "message", None), "content", None) or "").strip()
            if text and getattr(choice, "finish_reason", None) != "length":
                return text, "ok"
            reason = "reply cut off" if text else "empty reply"
        else:
            reason = type(failure).__name__
            if getattr(failure, "status_code", None) in (400, 401, 402, 403, 404):
                break
        if attempt < tries - 1:
            sleep(2 ** attempt)
    return None, reason


def shorten(client, model, messages, text, meter, *, context):
    """One request, never repeated, for the same notebook within the limit. Returns (text or None, reason)."""
    try:
        return ask(client, model, messages + [
            {"role": "assistant", "content": text},
            {"role": "user", "content": SHORTEN.format(size=len(text), limit=NOTEBOOK_CHARS)}], meter, 1, context=context)
    except ValueError as exc:  # the long text is already paid for, so it is kept
        if not str(exc).startswith("league budget exceeded"):
            raise
        return None, "budget spent"


def fit(text):
    """The text within the limit, without the line the limit falls in. If that would leave under half, the line is cut."""
    if len(text) <= NOTEBOOK_CHARS:
        return text
    whole = text[:max(0, text.rfind("\n", 0, NOTEBOOK_CHARS + 1))].rstrip()
    return whole if len(whole) >= NOTEBOOK_CHARS // 2 else text[:NOTEBOOK_CHARS]


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _belongs(what, found, expected):
    wrong = [k for k, v in expected.items() if found.get(k) != v]
    if wrong:
        raise RunError(f"{what} is not from this practice: {', '.join(wrong)}")


def _content(path):
    """A file's text; for an attempt's directory, the digest of every record in it: result row, signed log, transcript."""
    if not path.is_dir():
        return path.read_text(encoding="utf-8")
    return json.dumps({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(path.glob("*.jsonl"))})


class _Journal:
    """practice.json: digests of every attempt and notebook this practice made, and of the ledger as it stood after the
    last of them. Files copied in from elsewhere, and a ledger that lost anything, do not match it."""
    def __init__(self, path, ledger):
        self.path, self.ledger = path, ledger
        self.seen = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"files": {}, "bytes": 0, "sha256": digest("")}
        data = self._spend()[:self.seen["bytes"]]
        if hashlib.sha256(data).hexdigest() != self.seen["sha256"]:
            raise RunError(f"{ledger} does not hold the spend of this practice")

    def _spend(self):
        return self.ledger.read_bytes() if self.ledger.exists() else b""

    def add(self, name, text):
        data = self._spend()
        self.seen = {"files": {**self.seen["files"], name: digest(text)}, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        _write(self.path, json.dumps(self.seen, indent=1, sort_keys=True) + "\n")

    def check(self, name, path):
        if self.seen["files"].get(name) != digest(_content(path)):
            raise RunError(f"{path} is not in {self.path}: it was made elsewhere or changed since")


def _attempt(directory, identity):
    """The attempt's result row, after checking that it and its signed log are the ones `identity` describes."""
    rows = read_log(directory / "results.jsonl")
    for row in rows:  # more than one only when a technical failure was replayed; the last one counts
        _belongs(directory, row, {"challenge": identity["challenge"], "policy": identity["policy"], "heldout": None,
                                  "variant": identity["variant"], "notebook_sha256": identity["before"],
                                  "run": f"{identity['challenge']}.{identity['variant']}.{slug(identity['policy'])}"})
    row = rows[-1]
    if row["status"] == "finished":
        episode = directory / f"{row['run']}.jsonl"
        if not episode.exists() or hashlib.sha256(episode.read_bytes()).hexdigest() != row["episode_sha256"]:
            raise RunError(f"{episode} is not the log its result row describes")
        transcript = directory / f"{row['run']}.p1.messages.jsonl"
        if transcript.exists() and any(turn.get("match_id") != row["run"] for turn in read_log(transcript)):
            raise RunError(f"{transcript} holds turns of another run")
    return row


def _write(path, text):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def practice(spec, policy, output, *, ledger=None, **options):
    """Hold DIR for this process, then practise (see _practice)."""
    output = Path(output)
    ledger = Path(ledger or output / "spend.jsonl")
    check_ledger(output, ledger)
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".practice.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunError(f"another process is practising in {output}") from None
        return _practice(spec, policy, output, ledger, **options)


def _practice(spec, policy, output, ledger, *, attempts=5, budget=None, prices=None, client=None, run=run, **options):
    """Play `attempts` public attempts, updating the notebook after each. Returns the final notebook. An attempt with no
    game result (a technical fault) leaves the notebook as it was, and so does an update the model failed to write."""
    kind, model = resolve_policy(spec, policy)
    if kind != "llm":
        raise RunError("only llm: policies can practise")
    if budget is None or not prices:
        raise RunError("practice is paid and needs a budget and prices")
    from eval.league import BudgetMeter
    journal = _Journal(output / "practice.json", ledger)
    variants, notebook = sorted(public_ids(spec), key=lambda v: (v != "public", v)), ""
    for number in range(1, attempts + 1):
        saved, directory, before = output / f"notebook-{number}.json", output / f"attempt-{number}", notebook
        variant_id = variants[(number - 1) % len(variants)]
        played = directory / "results.jsonl"
        identity = {"attempt": number, "challenge": spec["id"], "policy": policy, "variant": variant_id, "before": digest(before)}
        if saved.exists():
            note = json.loads(saved.read_text(encoding="utf-8"))
            _belongs(saved, note, {**identity, "sha256": digest(note["notebook"])})
            journal.check(saved.name, saved)
            _attempt(directory, identity)
            journal.check(directory.name, directory)
            notebook = note["notebook"]
            _write(saved.with_suffix(".txt"), notebook)  # the copy --notebook reads always matches the record
            continue
        if any((output / f"notebook-{later}.json").exists() for later in range(number + 1, attempts + 1)):
            raise RunError(f"{saved} is missing but a later notebook exists")
        if played.exists():  # stopped between the attempt and its notebook update
            row = _attempt(directory, identity)
            journal.check(directory.name, directory)
        elif directory.exists() and any(directory.iterdir()):  # its transcript would run into the new one
            raise RunError(f"{directory} holds an attempt that never finished; move it away to play it again")
        else:
            run(spec, variant_id, policy, directory, notebook=notebook, ledger=ledger,
                budget=budget, prices=prices, **options)
            journal.add(directory.name, _content(directory))
            row = _attempt(directory, identity)
        note = {**identity, "run": row["run"], "episode_sha256": row.get("episode_sha256"), "score": row["score"], "status": row["status"],
                "failure_class": row["failure_class"], "update": "skipped: no game result"}
        episode, transcript = directory / f"{row['run']}.jsonl", directory / f"{row['run']}.p1.messages.jsonl"
        if row["status"] == "finished" and transcript.exists():
            if client is None:
                from openai import OpenAI
                client = OpenAI(max_retries=0, timeout=180.0)
            messages = update_messages(effective_spec(spec, variant(spec, variant_id)), notebook, row, attempt_record(transcript), read_log(episode))
            meter, context = BudgetMeter(ledger, budget, prices), {"match_id": f"{row['run']}.notebook-{number}"}
            text, note["update"] = ask(client, model, messages, meter, context=context)
            if text is not None and len(text) > NOTEBOOK_CHARS:  # a cut drops the end, usually the plan for the next attempt
                note["too_long"] = len(text)
                shorter, note["shortened"] = shorten(client, model, messages, text, meter, context=context)
                text = shorter or text
            if text is not None:
                notebook = fit(text)
                note["cut"] = len(text) - len(notebook)
        note.update(notebook=notebook, changed=notebook != before, sha256=digest(notebook))
        text = json.dumps(note, indent=1, sort_keys=True) + "\n"
        journal.add(saved.name, text)
        _write(saved.with_suffix(".txt"), notebook)
        _write(saved, text)
    return notebook


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m eval.skills.practice", description=__doc__.split("\n")[0])
    parser.add_argument("--challenge", required=True)
    parser.add_argument("--policy", required=True, help="llm:<model>")
    parser.add_argument("--output", required=True)
    parser.add_argument("--attempts", type=int, default=5)
    parser.add_argument("--ledger", help="spend file shared with other runs (default OUTPUT/spend.jsonl)")
    parser.add_argument("--budget", type=float, required=True, help="USD cap for the ledger")
    parser.add_argument("--prices", required=True, help="JSON {model: [input, output, cached] USD per million tokens}")
    parser.add_argument("--image")
    parser.add_argument("--max-seconds", type=float, default=3600)
    args = parser.parse_args(argv)
    spec = load().get(args.challenge)
    if spec is None:
        parser.error(f"unknown challenge {args.challenge}")
    try:
        practice(spec, args.policy, args.output, attempts=args.attempts, ledger=args.ledger, budget=args.budget,
                 prices=json.loads(args.prices), image=args.image, max_seconds=args.max_seconds)
    except RunError as exc:
        parser.error(str(exc))
    for number in range(1, args.attempts + 1):
        note = json.loads(Path(args.output, f"notebook-{number}.json").read_text())
        print(json.dumps({k: note[k] for k in ("attempt", "status", "score", "update", "changed")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
