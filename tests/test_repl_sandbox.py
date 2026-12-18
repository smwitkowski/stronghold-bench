import json
import os
import select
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


def test_close_kills_descendant_after_leader_exits():
    with REPLSession({}, sandbox="subprocess") as session:
        result = session.exec("import subprocess, sys; child = subprocess.Popen("
                              "[sys.executable, '-c', 'import time; time.sleep(10)'])")
        assert result.ok, result.stderr
        leader = session.worker.process
        # The child keeps stdout open after the worker exits on stdin EOF.
        with os.fdopen(os.dup(leader.stdout.fileno()), "rb") as pipe:
            leader.stdin.close()
            leader.wait(timeout=3)
            assert not select.select([pipe], [], [], 0)[0]
            session.close()
            assert select.select([pipe], [], [], 3)[0]
            assert pipe.read() == b""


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


def test_docker_limits(docker_image):
    with REPLSession({}) as s:
        assert s.exec("pass").ok
        info = json.loads(subprocess.check_output(["docker", "inspect", s.worker.name]))[0]
        host = info["HostConfig"]
        assert host["NanoCpus"] == 10**9 and host["CapDrop"] == ["ALL"]
        assert not host["Privileged"] and "no-new-privileges" in host["SecurityOpt"]
        assert not host["Binds"] and all(m["Type"] != "bind" for m in info["Mounts"])
        assert {"rw", "noexec", "nosuid", "size=64m"} <= set(host["Tmpfs"]["/tmp"].split(","))


def test_docker_oom_recovery(docker_image):
    with REPLSession({}) as s:
        assert s.exec("x=3").ok
        failed = s.exec("a=bytearray(1200 << 20)")
        assert not failed.ok and "crashed" in failed.stderr
        assert s.exec("print('x' in globals())").stdout == RESTART + "\nFalse\n"


def test_startup_failure_closes_worker(docker_image, monkeypatch):
    from env.container import _active

    with REPLSession({}) as s:
        def fail(*args, **kwargs):
            assert s.worker in _active
            raise EOFError
        monkeypatch.setattr(s, "_run", fail)
        before = _active.copy()
        with pytest.raises(RuntimeError, match="could not start"):
            s.exec("pass")
        assert s.worker is None and _active == before


def test_signal_continues_after_failed_removal(monkeypatch):
    import signal
    from unittest.mock import Mock
    from env import container

    events = []
    def fail():
        events.append("first")
        raise subprocess.CalledProcessError(1, "docker")

    first, second = Mock(), Mock()
    first.close.side_effect = fail
    second.close.side_effect = lambda: events.append("second")
    previous = lambda sig, frame: events.append((sig, frame))
    monkeypatch.setattr(container, "_active", [first, second])
    monkeypatch.setattr(container, "_previous_handlers", {signal.SIGTERM: previous})
    container._reap_on_signal(signal.SIGTERM, None)
    assert events == ["first", "second", (signal.SIGTERM, None)]


def test_failed_removal_is_retried(docker_image, monkeypatch):
    from env.container import _active

    session = REPLSession({})
    assert session.exec("pass").ok
    worker = session.worker
    pid = worker.process.pid
    kills = []
    real_killpg = os.killpg
    monkeypatch.setattr(os, "killpg", lambda pid, sig: (kills.append(pid), real_killpg(pid, sig)))
    try:
        with monkeypatch.context() as patch:
            patch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stderr="failed"))
            with pytest.raises(subprocess.CalledProcessError):
                session.close()
            assert session.worker is worker and worker in _active
    finally:
        session.close()
        # The retry removes the container by name; it never signals the reaped pid's group again.
        assert kills == [pid]
        try:
            assert session.worker is None and worker not in _active
        finally:
            worker.close()


def test_verifiers_rejects_repl_before_backend_start():
    from env.verifiers_env import CrusaderSingleEnvConfig

    with pytest.raises(ValueError, match="does not support REPL"):
        CrusaderSingleEnvConfig(opponent="repl:mock-scripted")
