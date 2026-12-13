"""Opt-in, bounded in-memory timings for private, in-process bridge diagnostics.

Off by default: nothing here runs unless a caller passes `create_app(timings=ServerTimings())`.
Records never enter HTTP replies or the signed log. Dump `list(timings.records)` as JSONL for
`python3 -m eval.server_timing --server`.
"""
from collections import deque
from contextvars import ContextVar
from hashlib import sha256
from time import perf_counter_ns


current = ContextVar("bridge_rpc_timing", default=None)
_MARKS = ("arrived", "dispatched", "worker", "waiting", "acquired", "returned")


class ServerTimings:
    """One recorder per private app. Inspect records only after the workers finish."""

    def __init__(self, capacity=16384, *, include_probes=False):
        if type(capacity) is not int or capacity <= 0:
            raise ValueError("expected positive timing capacity")
        if type(include_probes) is not bool:
            raise ValueError("include_probes must be boolean")
        self.records = deque(maxlen=capacity)
        self.origin = perf_counter_ns()
        self.include_probes = include_probes

    def dispatch(self, arrived, dispatched, call, *args):
        """Run on the existing worker. Append only after the referee releases its condition."""
        span = {"arrived_ns": arrived, "dispatched_ns": dispatched, "worker_ns": perf_counter_ns(),
                "_include_probes": self.include_probes}
        token = current.set(span)
        try:
            return call(*args)
        finally:
            current.reset(token)
            span["returned_ns"] = perf_counter_ns()
            del span["_include_probes"]
            mac = span.pop("_mac", None)
            if isinstance(mac, str):  # Only calls the referee logged as inputs can be joined.
                for name in _MARKS:
                    span[name + "_ns"] -= self.origin
                if "search_started_ns" in span:
                    span["search_started_ns"] -= self.origin
                # Bind to an existing log input without retaining its signature or arguments.
                span["input_digest"] = sha256(mac.encode()).hexdigest()
                self.records.append(span)


def measure_enumeration():
    """Record the initial candidate heap, before clearance fallback or any game probe."""
    span = current.get()
    if span is None or not span["_include_probes"]:
        return None
    started = perf_counter_ns()

    def enumerated(count):
        span["enumeration_ns"] = perf_counter_ns() - started
        span["candidates"] = count

    return enumerated


def measure_probes(accept):
    """Time candidate probes only. Menu checks and placement enumeration are separate."""
    span = current.get()
    if span is None or not span["_include_probes"]:
        return accept
    span["probes"] = span["probe_ns"] = 0

    def measured(x, y):
        span["_probing"] = True
        started = perf_counter_ns()
        try:
            return accept(x, y)
        finally:
            span["probe_ns"] += perf_counter_ns() - started
            span["probes"] += 1
            del span["_probing"]

    return measured


def probe_dispatch():
    """Mark a candidate's mailbox submission, excluding menu checks and builds."""
    span = current.get()
    if span is not None and span.get("_probing"):
        return span, perf_counter_ns()
    return None


def measure_acknowledgement(dispatch, ready):
    """Count only completed exchanges. The time to observe a clear includes polling delays."""
    posted = perf_counter_ns()
    span, started = dispatch
    reads = 0

    def observed():
        nonlocal reads
        reads += 1
        if not ready():
            return False
        elapsed = perf_counter_ns() - posted
        span["probe_dispatch_ns"] = span.get("probe_dispatch_ns", 0) + posted - started
        span["probe_ack_ns"] = span.get("probe_ack_ns", 0) + elapsed
        span["probe_acks"] = span.get("probe_acks", 0) + 1
        span["probe_ack_reads"] = span.get("probe_ack_reads", 0) + reads
        span["probe_first_read_acks"] = span.get("probe_first_read_acks", 0) + (reads == 1)
        return True

    return observed
