"""Check an authored save against its recorded sha256. Usage: python3 tools/check_save_hash.py bridge/saves/<name>.sav"""
import hashlib
import sys
from pathlib import Path

save = Path(sys.argv[1])
want = Path(f"{save}.sha256").read_text().split()[0]
got = hashlib.sha256(save.read_bytes()).hexdigest()
print("SAVE-HASH OK" if got == want else f"SAVE-HASH MISMATCH {got} != {want}")
sys.exit(0 if got == want else 1)
