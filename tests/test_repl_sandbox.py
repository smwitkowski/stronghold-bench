from pathlib import Path
import subprocess

import pytest

from repl.runtime import REPLSession, RESTART
from repl.sandbox import IMAGE


def test_docker_missing(monkeypatch):
    monkeypatch.setenv("PATH", "")
    with REPLSession({}) as s, pytest.raises(RuntimeError, match="Docker.*unavailable"):
        s.exec("pass")


def test_image_missing(monkeypatch):
    monkeypatch.setattr("repl.sandbox.IMAGE", "missing-repl-test:absent")
    with REPLSession({}) as s, pytest.raises(RuntimeError, match="missing-repl-test"):
        s.exec("pass")


def test_dev_environment(monkeypatch):
    monkeypatch.setenv("PRIVATE_TEST", "host")
    with REPLSession({}, sandbox="subprocess") as s:
        result = s.exec("""import os, sys, resource
assert 'PRIVATE_TEST' not in os.environ and not os.listdir()
assert sys.flags.isolated
assert resource.getrlimit(resource.RLIMIT_NOFILE)[0] <= 64
assert resource.getrlimit(resource.RLIMIT_CPU)[0] <= 120""")
        assert result.ok, result.stderr


@pytest.fixture(scope="session")
def docker_image():
    try:
        subprocess.run(["docker", "info"], check=True, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"Docker daemon unavailable: {exc}")
    subprocess.run(["docker", "build", "-f", "docker/Dockerfile.repl", "-t", IMAGE, "."],
                   cwd=Path(__file__).resolve().parents[1], check=True)


def test_docker_isolation(docker_image, tmp_path):
    sentinel = tmp_path / "host-only"
    sentinel.write_text("private")
    with REPLSession({}) as s:
        result = s.exec(f"""import os, socket
from pathlib import Path
assert os.getuid() == os.getgid() == 65534
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert not Path({str(sentinel)!r}).exists()
assert not Path({__file__!r}).exists()
assert [name for _, name in socket.if_nameindex()] == ['lo']
assert Path('/sys/fs/cgroup/pids.max').read_text().strip() == '64'
assert Path('/sys/fs/cgroup/memory.max').read_text().strip() == str(512 << 20)
Path('/tmp/test').write_text('ok')
""")
        assert result.ok, result.stderr


def test_docker_oom_recovery(docker_image):
    with REPLSession({}) as s:
        assert s.exec("x=3").ok
        failed = s.exec("a=bytearray(1200 << 20)")
        assert not failed.ok and "crashed" in failed.stderr
        assert s.exec("print('x' in globals())").stdout == RESTART + "\nFalse\n"
