"""Worker lifecycle. Subprocess mode offers no filesystem or network isolation."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import uuid

IMAGE = "stronghold-repl:local"
FLAGS = [
    "--rm", "-i", "--network=none", "--read-only", "--cap-drop=ALL",
    "--security-opt=no-new-privileges", "--memory=512m", "--cpus=1",
    "--pids-limit=64", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
    "--user", "65534:65534",
]


class Sandbox:
    def __init__(self, backend):
        self.name = self.directory = None
        options = {}
        if backend == "docker":
            self.name = "stronghold-repl-" + uuid.uuid4().hex
            try:
                subprocess.run(["docker", "image", "inspect", IMAGE], check=True,
                               capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError(f"Docker or {IMAGE} unavailable. Start Docker and run "
                                   f"docker build -f docker/Dockerfile.repl -t {IMAGE} .") from exc
            # Name lets us remove even a hung container independently of the CLI.
            command = ["docker", "run", *FLAGS, "--name", self.name, IMAGE]
        elif backend == "subprocess":
            self.directory = tempfile.TemporaryDirectory()
            options = dict(cwd=self.directory.name, env={"PYTHONHASHSEED": "0"})
            command = [sys.executable, "-I", "-u", str(Path(__file__).with_name("worker.py"))]
        else:
            raise ValueError("sandbox must be docker or subprocess")
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, start_new_session=True, **options)

    def close(self):
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (PermissionError, ProcessLookupError):
            self.process.kill()
        with self.process:
            if self.name:
                subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, timeout=10)
            if self.directory:
                self.directory.cleanup()
