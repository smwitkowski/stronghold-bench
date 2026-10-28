"""Cheat-Engine-style int32 scanner for the Crusader process, run as root on the docker host.

  memscan.py new VALUE        -> save every address holding VALUE
  memscan.py next VALUE       -> keep only saved addresses that now hold VALUE
  memscan.py show [N]         -> print saved addresses and current values
  memscan.py read ADDR [N]    -> dump N int32s from ADDR (hex)
"""
import array, json, os, re, subprocess, sys

STATE = "/root/memscan.json"


def pid():
    out = subprocess.run(["pgrep", "-f", "Stronghold Crusader.exe"], capture_output=True, text=True).stdout.split()
    # the real game is the biggest process with that name (the rest are wine stubs)
    return max(out, key=lambda p: int(open(f"/proc/{p}/statm").read().split()[1]))


def regions(p):
    for line in open(f"/proc/{p}/maps"):
        m = re.match(r"([0-9a-f]+)-([0-9a-f]+) (\S+)", line)
        lo, hi, perm = int(m[1], 16), int(m[2], 16), m[3]
        if perm.startswith("rw") and hi <= 0x80000000:
            yield lo, hi


def scan(value):
    p, hits = pid(), []
    with open(f"/proc/{p}/mem", "rb") as mem:
        for lo, hi in regions(p):
            try:
                mem.seek(lo); buf = mem.read(hi - lo)
            except OSError:
                continue
            a = array.array("i", buf[: len(buf) // 4 * 4])
            hits += [lo + 4 * i for i, v in enumerate(a) if v == value]
    return hits


def read(addrs):
    p, out = pid(), {}
    with open(f"/proc/{p}/mem", "rb") as mem:
        for a in addrs:
            mem.seek(a); out[a] = int.from_bytes(mem.read(4), "little", signed=True)
    return out


cmd = sys.argv[1]
if cmd == "new":
    hits = scan(int(sys.argv[2])); json.dump(hits, open(STATE, "w")); print(len(hits), "hits")
elif cmd == "next":
    want = int(sys.argv[2]); cur = read(json.load(open(STATE)))
    hits = [a for a, v in cur.items() if v == want]; json.dump(hits, open(STATE, "w")); print(len(hits), "hits")
    if len(hits) <= 20: print(" ".join(hex(a) for a in hits))
elif cmd == "show":
    for a, v in list(read(json.load(open(STATE))).items())[: int(sys.argv[2]) if len(sys.argv) > 2 else 20]:
        print(hex(a), v)
elif cmd == "read":
    base, n = int(sys.argv[2], 16), int(sys.argv[3]) if len(sys.argv) > 3 else 16
    for a, v in read([base + 4 * i for i in range(n)]).items():
        print(hex(a), v)
