"""Read live player state from a running Crusader 1.41 (HD, sha256 3bb0a8c1...ac5a) through /proc/<pid>/mem.

Addresses found by differential memory scans in a Castle Builder match on 2026-10-28 and checked
against the on-screen scribe's book across 4-5 readings each. They are for the human player (player 1);
other players' records are not mapped yet.

Time control needs the bench-bridge UCP3 module (bridge/ucp3), which pauses the game once the tick
counter reaches a target we write. Tick and pause addresses come from OpenSHC (same exe).

  python3 crusader_mem.py            # prints the current state as JSON (run as root next to the game)
  python3 crusader_mem.py advance N  # runs exactly N game ticks, then prints the state
"""
import json
import re
import subprocess
import sys
import time

POPULARITY_X100 = 0x0115F84C  # popularity * 100; the book shows it rounded down
HOUSING = 0x0115F860
POPULATION = 0x0115F864
TICK = 0x01FE7DA8  # GameCore.mapTimeInTicks
PAUSED = 0x01FEA054  # GameCore.gamePausedLogical
TAXES = 0x01161974  # 0..11; 3 = no tax, 0..2 bribes (OpenSHC ChangeTaxes writes player + 0x115DF80)
RATIONS = 0x01161978  # 0 none .. 4 double (ChangeRations writes player + 0x115DF84); 2 = normal
STOCK = 0x0115FCBC  # int32 per good, same indices as UCP3's startResources table
GOODS = {"wood": 2, "hops": 3, "stone": 4, "iron": 6, "pitch": 7, "wheat": 9, "bread": 10, "cheese": 11,
         "meat": 12, "apples": 13, "ale": 14, "gold": 15, "flour": 16, "bows": 17, "crossbows": 18,
         "spears": 19, "pikes": 20, "maces": 21, "swords": 22, "leather_armor": 23, "metal_armor": 24}


def game_pid():
    pids = subprocess.run(["pgrep", "-f", "Stronghold Crusader.exe"], capture_output=True, text=True).stdout.split()
    # the game is the largest process with that name; the others are Wine launcher stubs
    return max(pids, key=lambda p: int(open(f"/proc/{p}/statm").read().split()[1]))


def i32(pid, addr):
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(addr)
        return int.from_bytes(mem.read(4), "little", signed=True)


def write_i32(pid, addr, value):
    with open(f"/proc/{pid}/mem", "r+b") as mem:
        mem.seek(addr)
        mem.write(int(value).to_bytes(4, "little", signed=True))


def target_address(pid):
    log = open(f"/proc/{pid}/root/opt/crusader/ucp3.log", errors="replace").read()
    return int(re.findall(r"advance target at 0x([0-9A-F]+)", log)[-1], 16)


def mailbox_address(pid):
    log = open(f"/proc/{pid}/root/opt/crusader/ucp3.log", errors="replace").read()
    return int(re.findall(r"command mailbox at 0x([0-9A-F]+)", log)[-1], 16)


def queue_command(command_type, *params, pid=None, timeout=5):
    """Hand a command to the game's own command queue (bench-bridge picks it up on the next frame).
    It runs when game time next moves, like a click in the UI."""
    pid = pid or game_pid()
    box = mailbox_address(pid)
    for i, v in enumerate((list(params) + [0] * 6)[:6]):
        write_i32(pid, box + 4 + 4 * i, v)
    write_i32(pid, box, command_type)
    deadline = time.time() + timeout
    while i32(pid, box):
        if time.time() > deadline:
            raise TimeoutError("game did not pick up the command (is a match running?)")
        time.sleep(0.005)


# Game command types (OpenSHC Commands/GameCommandType.hpp)
PLACE_BUILDING, CHANGE_TAXES, CHANGE_RATIONS = 28, 34, 35
# Command building type (OpenSHC MappersEnum) and footprint side, read from the exe's own size table
# at 0x004FA550. Confirmed by placing via command: keep, granary, hovel, wheat_farm.
BUILDINGS = {
    "woodcutter": (51, 3), "stockpile": (52, 5), "hovel": (54, 4), "quarry": (56, 6), "keep": (60, 7),
    "wheat_farm": (70, 9), "hops_farm": (71, 9), "apple_orchard": (72, 11), "dairy_farm": (73, 10),
    "mill": (74, 3), "bakery": (75, 4), "brewery": (76, 4), "market": (77, 5), "hunters_post": (78, 3),
    "granary": (80, 4), "inn": (92, 5), "chapel": (95, 6), "church": (96, 9), "well": (330, 3),
}


def build(name, x, y, pid=None):
    kind, size = BUILDINGS[name]
    queue_command(PLACE_BUILDING, x, y, kind, size, 15, 0, pid=pid)


def set_tax(level, pid=None):
    queue_command(CHANGE_TAXES, level, pid=pid)


def set_rations(level, pid=None):
    queue_command(CHANGE_RATIONS, level, pid=pid)


def advance(ticks, pid=None, timeout=600):
    """Run exactly `ticks` game ticks. The game must be in a match and paused by the hook."""
    pid = pid or game_pid()
    start = i32(pid, TICK)
    write_i32(pid, target_address(pid), start + ticks)
    write_i32(pid, PAUSED, 0)
    deadline = time.time() + timeout
    while i32(pid, PAUSED) == 0:
        if time.time() > deadline:
            raise TimeoutError(f"game did not reach tick {start + ticks}")
        time.sleep(0.005)
    return i32(pid, TICK)


def read_state(pid=None):
    pid = pid or game_pid()
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def i32(addr):
            mem.seek(addr)
            return int.from_bytes(mem.read(4), "little", signed=True)
        return {"tick": i32(TICK), "paused": bool(i32(PAUSED)), "tax": i32(TAXES),
                "rations": i32(RATIONS), "popularity": i32(POPULARITY_X100) / 100, "population": i32(POPULATION), "housing": i32(HOUSING),
                "stock": {g: i32(STOCK + 4 * i) for g, i in GOODS.items()}}


if __name__ == "__main__":
    if sys.argv[1:2] == ["advance"]:
        advance(int(sys.argv[2]))
    print(json.dumps(read_state()))
