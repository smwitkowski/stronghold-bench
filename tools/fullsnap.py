"""fullsnap.py snap NAME            -> dump all writable game memory below 2 GB, plus the book crop
   fullsnap.py match NAME=LO-HI ... -> int32 addresses inside the range in every named snapshot"""
import array, pickle, subprocess, sys
exec(open("/root/memscan.py").read().split("cmd = sys.argv[1]")[0])
if sys.argv[1] == "snap":
    p, out = pid(), []
    with open(f"/proc/{p}/mem", "rb") as mem:
        for lo, hi in regions(p):
            try:
                mem.seek(lo); out.append((lo, mem.read(hi - lo)))
            except OSError:
                pass
    subprocess.run(["/root/book.sh"]); subprocess.run(["cp", "/root/book.png", f"/root/book-{sys.argv[2]}.png"])
    pickle.dump(out, open(f"/root/full-{sys.argv[2]}.pkl", "wb"))
    print(len(out), "regions", sum(len(b) for _, b in out) // 2**20, "MB")
else:
    cands = None
    for arg in sys.argv[2:]:
        name, rng = arg.split("=")
        lo_v, hi_v = (int(x) for x in rng.split("-")) if "-" in rng else (int(rng),) * 2
        s = set()
        for base, buf in pickle.load(open(f"/root/full-{name}.pkl", "rb")):
            a = array.array("i", buf[: len(buf) // 4 * 4])
            s.update(base + 4 * i for i, v in enumerate(a) if lo_v <= v <= hi_v and (cands is None or base + 4 * i in cands))
        cands = s
    print(len(cands), " ".join(hex(x) for x in sorted(cands)[:40]))
