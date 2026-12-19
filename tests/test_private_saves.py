import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_only_save_checksums_are_tracked():
    tracked = set(subprocess.check_output(
        ["git", "ls-files", "-z"], cwd=ROOT, text=True
    ).split("\0"))
    assert not {path for path in tracked if path.lower().endswith(".sav")}
    for scenario in (ROOT / "bridge/scenarios").glob("*.json"):
        name = json.loads(scenario.read_text())["save"]
        assert f"bridge/saves/{name}.sav.sha256" in tracked, scenario


def test_image_requires_matching_private_save(tmp_path):
    scenarios = tmp_path / "bridge/scenarios"
    scenarios.mkdir(parents=True)
    (scenarios / "demo.json").write_text('{"save": "demo"}')
    save = tmp_path / "bridge/saves/demo.sav"
    save.parent.mkdir()
    digest = hashlib.sha256(b"fixture").hexdigest()
    save.with_suffix(".sav.sha256").write_text(f"{digest}  bridge/saves/demo.sav\n")

    def check():
        return subprocess.run([sys.executable, ROOT / "scripts/check-saves.py"],
                              cwd=tmp_path, capture_output=True, text=True)

    missing = check()
    assert missing.returncode and "Missing private save bridge/saves/demo.sav" in missing.stderr
    save.write_bytes(b"wrong")
    mismatch = check()
    assert mismatch.returncode and "SHA-256 mismatch for bridge/saves/demo.sav" in mismatch.stderr
    save.write_bytes(b"fixture")
    check().check_returncode()
