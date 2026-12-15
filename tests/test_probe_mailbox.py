"""Short process-memory writes and reads fail closed: nothing stale or partial is published, nothing is retried."""
import struct
from types import SimpleNamespace as NS

import pytest

from bridge import memory

PROBE, LOCAL = 0x7F000002, 0x01A275DC


class Game:
    """Byte-array process memory. Writing a nonzero command word publishes the mailbox; the game answers at once."""
    box, slot, speed = 32, 80, 120

    def __init__(self, monkeypatch, replies=(), local=1):
        self.data = bytearray(128)
        self.replies = iter(replies)
        self.local = local
        self.short_writes, self.short_reads = {}, {}  # absolute address -> bytes actually transferred
        self.writes, self.published, self.result_reads = [], [], []
        self.now = 0.0
        mem = memory.GameMemory("fixture")
        mem._fd = 123
        mem._addresses = {"command mailbox": self.box, "placement check": self.slot}
        monkeypatch.setattr(memory, "_process_memories", {"fixture": mem})
        monkeypatch.setattr(memory, "_PLACE_SLOT", {})
        monkeypatch.setattr(memory, "os", NS(pread=self.pread, pwrite=self.pwrite))
        monkeypatch.setattr(memory, "time", NS(time=lambda: self.now, sleep=self.sleep))

    def sleep(self, seconds):
        self.now += seconds

    def pwrite(self, fd, data, addr):
        n = self.short_writes.get(addr, len(data))
        self.writes.append((addr - self.box, n))
        self.data[addr:addr + n] = data[:n]
        if addr == self.box and any(self.data[addr:addr + 4]):
            self.published.append(struct.unpack_from("<8i", self.data, self.box))
            if self.published[-1][0] == PROBE:
                reason, offered = next(self.replies)
                struct.pack_into("<iii", self.data, self.slot, reason is not None, reason or 0, offered)
            struct.pack_into("<i", self.data, self.box, 0)
        return n

    def pread(self, fd, size, addr):
        if addr == LOCAL:
            return struct.pack("<i", self.local)
        if self.slot <= addr < self.slot + 12:
            self.result_reads.append((addr - self.slot, size))
        return bytes(self.data[addr:addr + self.short_reads.get(addr, size)])


def seat2_then_seat1(monkeypatch):
    game = Game(monkeypatch, [(9, 1), (None, 1)])
    assert memory.game_refuses("armory", 100, 90, pid="fixture", menu=True, player=2) == 9
    assert game.published == [(PROBE, 100, 90, 81, 4, 0, 0, 2)]
    game.writes.clear()
    game.result_reads.clear()
    return game


def refuse_short(game, addr, n):
    game.short_writes[addr] = n
    with pytest.raises(memory.RealGameError, match="short process memory write"):
        memory.game_refuses("armory", 105, 93, pid="fixture", menu=True, player=1)
    # Nothing after the short write: no retry, no publication, no reply read.
    assert game.writes[-1] == (addr - game.box, n) and len(game.published) == 1 and not game.result_reads


@pytest.mark.parametrize("offset,n", [(4, 0), (12, 2), (24, 3)])
def test_short_parameter_write_is_never_published(monkeypatch, offset, n):
    game = seat2_then_seat1(monkeypatch)
    refuse_short(game, game.box + offset, n)
    assert (28, 4) not in game.writes


def test_short_tag_write_cannot_keep_the_previous_seats_tag(monkeypatch):
    game = seat2_then_seat1(monkeypatch)
    refuse_short(game, game.box + 28, 0)
    assert struct.unpack_from("<i", game.data, game.box + 28)[0] == 2  # Seat 2's tag is still there, unpublished.


def test_short_command_write_fails_closed_without_retry(monkeypatch):
    # Nothing published and seat 2's reply is still in the slot: the probe must not wait, read or write again.
    # A 1-3 byte command write cannot happen: the mailbox is 4-byte aligned (next test) and the kernel copies
    # an aligned word whole or not at all.
    game = seat2_then_seat1(monkeypatch)
    game.replies = iter([(None, 1)])  # What the game would answer to a stale word on main.
    n = game.short_writes[game.box] = 0
    with pytest.raises(memory.RealGameError, match="short process memory write"):
        memory.game_refuses("armory", 105, 93, pid="fixture", menu=True, player=1)
    assert game.writes[-1] == (0, n) and [w for w in game.writes if w[0] == 0] == [(0, n)]
    assert not game.result_reads and game.now == 0


def test_misaligned_mailbox_is_refused_before_any_write(monkeypatch):
    game = Game(monkeypatch)
    memory._process_memories["fixture"]._addresses["command mailbox"] = game.box + 1
    with pytest.raises(memory.RealGameError, match="not 4-byte aligned"):
        memory.queue_command(23, 1, pid="fixture", player=2)
    assert not game.writes and not game.published


def test_short_non_placement_writes_fail_closed(monkeypatch):
    game = Game(monkeypatch)
    game.short_writes[game.speed] = 1
    with pytest.raises(memory.RealGameError, match="short process memory write at 0x78"):
        memory.write_i32("fixture", game.speed, 1000)
    game.short_writes = {game.box + 8: 0}
    with pytest.raises(memory.RealGameError, match="short process memory write"):
        memory.queue_command(23, -1, 2, 3, 4, 5, 6, pid="fixture", player=2)
    assert game.writes[-1] == (8, 0) and not game.published


def test_short_reply_read_fails_closed(monkeypatch):
    # Guard: main already checks reads. A truncated reply must not read as an acceptance.
    game = Game(monkeypatch, [(None, 1)])
    game.short_reads[game.slot] = 3
    with pytest.raises(memory.RealGameError, match="short process memory read"):
        memory.game_refuses("quarry", 17, 34, pid="fixture", menu=True, player=2)
    assert len(game.published) == 1


class FrameGame(Game):
    """Answers the mailbox only on frames every 1.5 ms of (fake) time, as a paused game does."""
    frame = 0.0015

    def __init__(self, monkeypatch, replies=()):
        super().__init__(monkeypatch, replies)
        self.sleeps, self.pending = [], False

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        before, self.now = self.now, self.now + seconds
        if self.pending and int(self.now / self.frame) > int(before / self.frame):  # a frame passed: answer
            self.pending = False
            super().pwrite(0, self.data[self.box:self.box + 4], self.box)

    def pwrite(self, fd, data, addr):
        if addr == self.box and any(data):  # publish now, answer on the next frame
            self.writes.append((0, 4))
            self.data[addr:addr + 4] = data
            self.pending = True
            return 4
        return super().pwrite(fd, data, addr)


def test_probes_poll_every_half_ms_with_unchanged_decisions(monkeypatch):
    replies = [(None, 1), (0, 1), (9, 1), (0, 0), (3, 1)]
    game = FrameGame(monkeypatch, replies)
    spots = [(17, 34), (18, 34), (19, 34), (20, 34), (21, 34)]
    got = [memory.game_refuses("quarry", x, y, pid="fixture", menu=True, player=2) for x, y in spots]
    assert got == [None, 0, 9, memory.HIDDEN, 3]
    assert [p[1:3] for p in game.published] == spots  # same order, one at a time
    assert set(game.sleeps) == {0.0005}
    assert game.now <= len(spots) * (game.frame + 0.0005)  # each probe ends within a poll of its frame
    # Ordinary commands keep the 2 ms poll.
    game.sleeps.clear()
    memory.queue_command(23, 1, pid="fixture", player=2)
    assert set(game.sleeps) == {0.002}
