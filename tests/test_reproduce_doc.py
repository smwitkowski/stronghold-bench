"""docs/REPRODUCE.md's fenced commands must name real modules, subcommands and flags: each is checked against the
module's own argparse --help (run in a subprocess, so no command does any work)."""
import os
import re
import subprocess
import sys
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "REPRODUCE.md"


def commands():
    text = DOC.read_text()
    blocks = re.findall(r"```sh\n(.*?)```", text, re.S)
    lines = [line.strip() for block in blocks for line in block.replace("\\\n", " ").splitlines()]
    return [line for line in lines if line.startswith("python -m eval.")]


@cache
def help_text(*argv):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(ROOT / p) for p in (".", "bridge", "sdk"))}
    done = subprocess.run([sys.executable, "-m", *argv, "--help"], capture_output=True, text=True, cwd=ROOT, env=env,
                          timeout=60)
    assert done.returncode == 0, f"{' '.join(argv)} --help failed: {done.stderr[-400:]}"
    return done.stdout


def test_every_fenced_command_names_a_real_module_subcommand_and_flags():
    found = commands()
    assert len(found) >= 15
    for line in found:
        words = line.split()
        module = words[2]
        top = help_text(module)
        choices = re.search(r"positional arguments:\n\s+\{([a-z_,-]+)\}", top)
        argv = [module]
        if choices:
            sub = words[3]
            assert sub in choices.group(1).split(","), f"{line}: {sub!r} is not a subcommand of {module}"
            argv.append(sub)
        usage = help_text(*argv)
        for flag in re.findall(r"(?<!\S)(--[a-z][a-z0-9-]*|-[a-z])(?=\s|$)", " ".join(words[3:])):
            assert re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", usage), f"{line}: {flag} not in {' '.join(argv)} --help"


def test_the_doc_covers_every_published_number_and_names_no_host_path_or_key():
    text = DOC.read_text()
    modules = {line.split()[2] for line in commands()}
    assert {"eval.results", "eval.dataset", "eval.replay_viewer", "eval.clips", "eval.skills", "eval.league",
            "eval.cpu_ladder"} <= modules
    for needed in ("REPLAY-SAME (unauthenticated original)", "spend.jsonl", "heldout_commitment", "--budget", "--prices"):
        assert needed in text
    for banned in ("/root", "/Users/", "/home/", "droplet", "crusader-bench", "stronghold-ops", "@", "ssh "):
        assert banned not in text, banned
    assert not re.search(r"\b[0-9a-f]{32,}\b", text), "no key-like hex"
