"""Standalone stdlib worker. Only the host can authorize a submission."""
import contextlib
import io
import itertools
import json
import sys
import traceback


class Output(io.StringIO):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit
        self.truncated = False

    def write(self, text):
        remaining = max(0, self.limit - self.tell())
        if len(text) > remaining:
            self.truncated = True
        super().write(text[:remaining])
        return len(text)

    def result(self):
        text = self.getvalue()
        if self.truncated:
            marker = "...[truncated]"[:self.limit]
            return text[:self.limit - len(marker)] + marker
        return text


def dev_limits():
    try:
        import resource
    except ImportError:
        return
    for name, limit in (("AS", 512 << 20), ("CPU", 120), ("NOFILE", 64)):
        kind = getattr(resource, "RLIMIT_" + name, None)
        if kind is not None:
            try:
                _, hard = resource.getrlimit(kind)
                if hard != resource.RLIM_INFINITY:
                    limit = min(limit, hard)
                resource.setrlimit(kind, (limit, limit))
            except (OSError, ValueError):
                pass  # Some platforms expose limits they cannot set.


def main():
    source, sink = sys.stdin, sys.stdout
    ids = itertools.count()
    ns = {"__name__": "__main__"}
    limit = 4000
    submission = None

    def send(message):
        print(json.dumps(message, allow_nan=False), file=sink, flush=True)

    def proxy(name, submits):
        def call(*args, **kwargs):
            nonlocal submission
            ident = str(next(ids))
            send(dict(op="call", id=ident, tool=name, args=args, kwargs=kwargs))
            reply = json.loads(source.readline())
            if reply["op"] != "call_result" or reply["id"] != ident:
                raise RuntimeError("unexpected RPC reply")
            if not reply["ok"]:
                raise ValueError(reply["error"])
            if submits:
                submission = reply["value"]
            return reply["value"]
        return call

    def configure(names, final, chars, dev):
        nonlocal limit
        if dev:
            dev_limits()
        limit = chars
        del ns["_configure"]
        for name in names:
            ns[name] = proxy(name, name == final)

    ns["_configure"] = configure
    for line in source:
        request = json.loads(line)
        if request["op"] != "exec":
            raise RuntimeError("expected exec")
        submission = None
        out, err = Output(limit), Output(limit)
        ok = True
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                exec(request["code"], ns)
            except MemoryError:
                raise
            except Exception:
                ok = False
                traceback.print_exc(limit=-4)
        send(dict(op="exec_result", id=request["id"], ok=ok, stdout=out.result(),
                  stderr=err.result(), submitted=submission is not None, submission=submission))


if __name__ == "__main__":
    main()
