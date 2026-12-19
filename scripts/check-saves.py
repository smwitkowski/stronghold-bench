"""Check the private image's scenario saves from the repository root."""
import hashlib
import json
from pathlib import Path

scenarios = sorted(Path("bridge/scenarios").glob("*.json"))
if not scenarios:
    raise SystemExit("No scenarios found in bridge/scenarios")
names = {json.loads(path.read_text())["save"] for path in scenarios}
for name in sorted(names):
    save = Path("bridge/saves") / f"{name}.sav"
    pin = save.with_suffix(".sav.sha256")
    if not save.is_file():
        raise SystemExit(f"Missing private save {save}. See bridge/saves/README.md")
    if not pin.is_file():
        raise SystemExit(f"Missing checksum {pin}")
    actual = hashlib.sha256(save.read_bytes()).hexdigest()
    if pin.read_text().split() != [actual, str(save)]:
        raise SystemExit(f"SHA-256 mismatch for {save} (got {actual}). Check {pin}")
print(f"Verified {len(names)} private saves for {len(scenarios)} scenarios.")
