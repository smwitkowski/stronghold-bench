"""Offline coverage for the bridge start record's file hashes."""

import hashlib
import io

import pytest

from bridge import memory


def test_pins_hash_binary_inputs_in_bounded_reads(monkeypatch):
    class BoundedReader(io.BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 1024 * 1024
            return super().read(size)

    exe = bytes(range(256)) * 4096 + b"tail"
    files = {
        "Stronghold Crusader.exe": exe,
        "init.lua": b"init",
        "definition.yml": b"",
        "example.sav": b"\x00\xff",
    }

    def fake_open(path, mode="r"):
        name = path.rsplit("/", 1)[-1]
        if name == "ucp-version.yml":
            return io.StringIO("major: 3\nminor: 1\npatch: 2\nsha: abc\n")
        assert mode == "rb"
        return BoundedReader(files[name])

    monkeypatch.setattr(memory, "open", fake_open, raising=False)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    assert memory.pins(123, "example") == {
        "exe_sha256": hashes["Stronghold Crusader.exe"],
        "ucp3_version": "3.1.2-abc",
        "module_sha256": hashes["init.lua"] + ":" + hashes["definition.yml"],
        "save_sha256": hashes["example.sav"],
    }


def test_hash_does_not_return_partial_digest_on_read_failure(monkeypatch):
    class FailingReader(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise OSError("read failed")
            return super().read(size)

    stream = FailingReader(b"prefix")
    monkeypatch.setattr(memory, "open", lambda path, mode: stream, raising=False)
    with pytest.raises(OSError, match="read failed"):
        memory._sha256("example.sav")
    assert stream.closed
