"""One synchronous session per match/run. Only register trusted host callbacks."""
from dataclasses import dataclass
import json
import os
import select
import threading
from time import monotonic

from pydantic import BaseModel, ValidationError

from .sandbox import Sandbox

RESTART = "[REPL restarted after timeout/crash; previous Python variables were cleared.]"
MAX_FRAME = 8 << 20


@dataclass
class ExecResult:
    ok: bool
    stdout: str
    stderr: str
    submission: BaseModel | None = None

    @property
    def submitted(self):
        return self.submission is not None


def _remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError("REPL timeout")
    return seconds


def _send(stream, message, deadline):
    data = memoryview((json.dumps(message, allow_nan=False) + "\n").encode())
    while data:
        if not select.select([], [stream], [], _remaining(deadline))[1]:
            raise TimeoutError("REPL write timeout")
        try:
            data = data[os.write(stream.fileno(), data):]
        except BlockingIOError:
            continue


def _receive(stream, deadline):
    # Bound partial lines too. readline() after select could block indefinitely.
    line = bytearray()
    while len(line) <= MAX_FRAME:
        if not select.select([stream], [], [], _remaining(deadline))[0]:
            raise TimeoutError("REPL compute/wall timeout")
        chunk = os.read(stream.fileno(), 65536)
        if not chunk:
            raise EOFError
        line.extend(chunk)
        if len(line) > MAX_FRAME:
            break
        if b"\n" in chunk:
            msg = json.loads(line)
            if isinstance(msg, dict) and isinstance(msg.get("id"), str):
                return msg
            break
    raise ValueError("invalid worker frame")


class MeterError(ValueError):
    """A fatal host accounting error, never a recoverable worker reply."""


class REPLSession:
    """Use as a context manager. Each exec can return one validated submission.

    FINAL takes a single payload. Named turn functions accept model fields
    positionally (in declaration order) or by keyword. Dispatch validated
    orders from result.submission on the host. Callbacks must set their own
    I/O deadlines since Python cannot cancel an in-flight host operation.
    """
    def __init__(self, tools, final_model=None, *, submission_name="FINAL", sandbox="docker",
                 max_stdout_chars=4000, compute_timeout_s=10.0, rpc_timeout_s=60.0,
                 exec_wall_s=120.0, validation_context=None):
        self.tools = dict(tools)
        self.final_model = final_model
        self.validation_context = validation_context
        self.final = submission_name if final_model is not None else None
        if self.final in self.tools:
            raise ValueError("submission name conflicts with a tool")
        self.backend = sandbox
        self.limit = max_stdout_chars
        self.compute = compute_timeout_s
        self.rpc = rpc_timeout_s
        self.wall = exec_wall_s
        self.worker = None
        self.restart = False
        self.serial = 0
        self._lock = threading.RLock()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self._lock:
            if self.worker:
                self.worker.close()
                self.worker = None

    def _validate(self, args, kwargs):
        if self.final == "FINAL":
            if len(args) == 1 and not kwargs:
                payload = args[0]
            elif not args and set(kwargs) == {"payload"}:
                payload = kwargs["payload"]
            else:
                raise ValueError("expected FINAL(payload)")
        else:
            fields = list(self.final_model.model_fields)
            if len(args) > len(fields) or kwargs.keys() & set(fields[:len(args)]):
                raise ValueError("duplicate or excess submission arguments")
            payload = {**dict(zip(fields, args)), **kwargs}
        return self.final_model.model_validate(payload, context=self.validation_context)

    def _callback(self, msg, submitted, wall):
        name, args, kwargs = msg["tool"], msg["args"], msg["kwargs"]
        if not isinstance(name, str) or not isinstance(args, list) or not isinstance(kwargs, dict):
            raise ValueError("invalid call")
        reply = dict(op="call_result", id=msg["id"], ok=False)
        # Callbacks own live game clients and reservations. Drain synchronously,
        # then discard late replies. Never abandon a thread with match state.
        deadline = min(wall, monotonic() + self.rpc)
        model = None
        try:
            if submitted:
                raise ValueError("already submitted")
            if name == self.final:
                model = self._validate(args, kwargs)
                value = model.model_dump(mode="json")
            elif name in self.tools:
                value = self.tools[name](*args, **kwargs)
            else:
                raise ValueError("unknown tool")
            json.dumps(value, allow_nan=False)
            reply.update(ok=True, value=value)
        except MeterError:
            raise
        except ValidationError as exc:
            errors = exc.errors(include_input=False, include_url=False, include_context=False)
            reply["error"] = "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors[:8])[:1000]
        except (TypeError, ValueError) as exc:
            reply["error"] = str(exc)[:1000]
        except Exception:
            reply["error"] = "host tool failed"
        _remaining(deadline)
        return reply, model if reply["ok"] else None

    def _run(self, code, wall, boot=False, bindings=None):
        self.serial += 1
        ident = str(self.serial)
        process = self.worker.process
        deadline = wall if boot else monotonic() + self.compute
        _send(process.stdin, dict(op="exec", id=ident, code=code, bindings=bindings), min(deadline, wall))
        while True:
            msg = _receive(process.stdout, min(deadline, wall))
            _remaining(min(deadline, wall))
            if msg["op"] == "exec_result" and msg["id"] == ident:
                # Never use the worker's submitted/submission claims.
                if type(msg["ok"]) is not bool:
                    raise ValueError("invalid status")
                return ExecResult(msg["ok"], self._cap(msg["stdout"]), self._cap(msg["stderr"]),
                                  self.submission)
            if boot or msg["op"] != "call":
                raise ValueError("unexpected worker message")
            start = monotonic()
            reply, model = self._callback(msg, self.submission is not None, wall)
            if model is not None:
                self.submission = model
            deadline += monotonic() - start
            _send(process.stdin, reply, min(deadline, wall))

    def _cap(self, text):
        if not isinstance(text, str):
            raise ValueError("invalid output")
        if len(text) <= self.limit:
            return text
        marker = "...[truncated]"[:self.limit]
        return text[:self.limit - len(marker)] + marker

    def exec(self, code, *, bindings=None):
        with self._lock:
            return self._exec(code, bindings)

    def _exec(self, code, bindings):
        wall = monotonic() + self.wall
        self.submission = None
        if self.worker is None:
            self.worker = Sandbox(self.backend)
            names = list(self.tools) + ([self.final] if self.final else [])
            config = (names, self.limit, self.backend == "subprocess")
            try:
                os.set_blocking(self.worker.process.stdin.fileno(), False)
                if not self._run(f"_configure{config!r}", wall, boot=True).ok:
                    raise ValueError("worker configuration failed")
            except (EOFError, OSError, ValueError, KeyError, RecursionError) as exc:
                self.close()
                raise RuntimeError(f"could not start {self.backend} REPL worker") from exc
        notice = RESTART + "\n" if self.restart else ""
        try:
            result = self._run(code, wall, bindings=bindings)
            self.restart = False
        except MeterError:
            self.close()
            raise
        except (EOFError, OSError, ValueError, KeyError, RecursionError) as exc:
            self.restart = True
            self.close()
            error = str(exc) if isinstance(exc, TimeoutError) else "REPL worker crashed"
            result = ExecResult(False, "", error, self.submission)
        result.stdout = self._cap(notice + result.stdout)
        return result
