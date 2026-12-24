"""docs/REPRODUCE.md's commands must parse: every line of its sh blocks runs through its module's real argparse parser
(main(argv) with parse_args stopped right after it returns, so no command does any work), with typed stand-ins for the
placeholders and no abbreviated flags. The one non-Python line is matched as written. Flags named in the prose must
exist on one of those parsers."""
import argparse
import importlib
import re
import shlex
from pathlib import Path
from unittest import mock

import pytest

DOC = Path(__file__).resolve().parent.parent / "docs" / "REPRODUCE.md"
MODULES = {"eval.skills": "eval.skills.__main__"}  # packages run through their __main__
STANDINS = {"USD": "5.0"}  # placeholders the parser types; every other placeholder is a str or path argument
CMP = "cmp OUT/results.json OUT2/results.json && cmp OUT/summary.md OUT2/summary.md"


class Parsed(Exception):
    def __init__(self, parser):
        self.parser = parser


def options(parser):
    """Every option string of parser and its subparsers."""
    found = set()
    for action in parser._actions:
        found.update(action.option_strings)
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                found |= options(sub)
    return found


def parse(module, argv):
    """The parser main() built, after it parsed argv; SystemExit if argparse refused argv."""
    original = argparse.ArgumentParser.parse_args

    def stop(self, args=None, namespace=None):
        original(self, args, namespace)
        raise Parsed(self)
    with mock.patch.object(argparse.ArgumentParser, "parse_args", stop):
        try:
            importlib.import_module(MODULES.get(module, module)).main(argv)
        except Parsed as done:
            return done.parser
    raise AssertionError(f"{module}: main returned without parsing")


def lines(text):
    blocks = re.findall(r"```sh\n(.*?)```", text, re.S)
    return [line.strip() for block in blocks for line in block.replace("\\\n", " ").splitlines() if line.strip()]


def check(text):
    """[problems] with the page's commands; also returns the modules and parsers seen."""
    problems, parsers = [], {}
    found = lines(text)
    others = [line for line in found if not line.startswith("python -m eval.")]
    if others != [CMP]:
        problems.append(f"non-Python lines {others}, expected only the results cmp check")
    results = [line for line in found if line.startswith("python -m eval.results ")]
    if [shlex.split(line)[shlex.split(line).index("-o") + 1] for line in results if "-o" in shlex.split(line)] != ["OUT", "OUT2"]:
        problems.append("the cmp check must compare the two eval.results builds, -o OUT and -o OUT2")
    for line in found:
        if not line.startswith("python -m eval."):
            continue
        words = shlex.split(line)
        module, argv = words[2], [STANDINS.get(w, w) for w in words[3:]]
        try:
            parser = parse(module, argv)
        except SystemExit as exc:
            problems.append(f"{line}: argparse refused it (exit {exc.code})")
            continue
        parsers[module] = parser
        known = options(parser)
        problems += [f"{line}: {w} is not spelled as the parser defines it" for w in argv
                     if w.startswith("-") and not re.fullmatch(r"-?\d+(\.\d+)?", w) and w not in known]
    known = set().union(*map(options, parsers.values())) if parsers else set()
    spans = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.S))  # every inline code span, then every flag in it
    prose = {flag for span in spans for flag in re.findall(r"(?<![\w-])(--[a-z][a-z0-9_-]*)", span)}
    problems += [f"prose flag {flag} is on none of the page's parsers" for flag in sorted(prose - known)]
    return problems, parsers


def test_every_command_on_the_page_parses_with_the_real_cli(capsys):
    problems, parsers = check(DOC.read_text())
    assert problems == []
    assert {"eval.results", "eval.dataset", "eval.replay_viewer", "eval.clips", "eval.skills", "eval.league",
            "eval.cpu_ladder", "eval.verify"} <= set(parsers)
    assert len(lines(DOC.read_text())) >= 20


def test_readme_analyzer_example_parses_with_the_real_cli():
    readme = (DOC.parent.parent / "README.md").read_text()
    [line] = [line for line in lines(readme) if line.startswith("python -m eval.repl_analyze ")]
    argv = [STANDINS.get(word, word) for word in shlex.split(line)[3:]]
    known = options(parse("eval.repl_analyze", argv))
    assert [w for w in argv if w.startswith("-") and w not in known] == []


@pytest.mark.parametrize("old,new,why", [
    ("--heldout HELDOUT_FILE --allow-legacy-count", "--heldout HELDOUT_FILE --allow_legacy_count", "argparse refused"),
    ("-o CAPTURE.replay.jsonl --image IMAGE", "-o CAPTURE.replay.jsonl --image", "argparse refused"),
    ("--heldout HELDOUT_FILE --allow-legacy-count", "--heldout HELDOUT_FILE --allow-legacy", "not spelled as"),
    ("--budget USD --prices PRICES --max-seconds 3600\npython -m eval.cpu_ladder",
     "--budget USD --prices PRICES --max-sec 3600\npython -m eval.cpu_ladder", "not spelled as"),
    ("cmp OUT/results.json OUT2/results.json", "diff OUT/results.json OUT2/results.json", "non-Python lines"),
    ("`--resamples` (default", "`--resample-count` (default", "prose flag --resample-count"),
    ("--variant VARIANT_ID --heldout FILE`", "--variant VARIANT_ID --heldotu FILE`", "prose flag --heldotu"),
], ids=["underscore-flag", "missing-value", "abbreviation", "abbreviated-max-seconds", "other-compare", "prose-flag",
        "second-prose-flag"])
def test_a_broken_command_fails_the_check(capsys, old, new, why):
    text = DOC.read_text()
    assert text.count(old) == 1
    problems, _ = check(text.replace(old, new))
    assert any(why in p for p in problems), problems


def test_the_doc_covers_every_published_number_and_names_no_host_path_or_key():
    text = DOC.read_text()
    for needed in ("REPLAY-SAME (unauthenticated original)", "spend.jsonl", "heldout_commitment", "--budget", "--prices"):
        assert needed in text
    for banned in ("/root", "/Users/", "/home/", "droplet", "crusader-bench", "stronghold-ops", "@", "ssh "):
        assert banned not in text, banned
    assert not re.search(r"\b[0-9a-f]{32,}\b", text), "no key-like hex"
