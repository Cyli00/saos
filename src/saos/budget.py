from __future__ import annotations

import math
import sys
import time
from contextlib import contextmanager

from saos.protocol import ErrorCode, SaosError


class Stop(BaseException):
    pass


class Budget:
    def __init__(self, seconds, should_cancel=None):
        if seconds is not None and (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
                                    or not math.isfinite(seconds) or seconds <= 0):
            raise SaosError(ErrorCode.BAD_ARGS, "max_seconds must be finite and positive")
        self.seconds = seconds
        self.should_cancel = should_cancel
        self.started = time.monotonic()
        self.stopped_by = None
        self.next_check = self.started
        self.result = {"initial_merit": None, "final_merit": None, "evaluations": 0,
                       "accepted_steps": 0, "rejected_steps": 0, "converged": False}
        self.best = None
        self.files = set()

    def watch(self, fn):
        paths = getattr(fn, "_saos_budget_files", ())
        if not paths and hasattr(fn, "__code__"):
            paths = (fn.__code__.co_filename,)
        self.files.update(path.replace("\\", "/").lower() for path in paths)

    def remaining(self):
        return None if self.seconds is None else max(0.0, self.seconds - (time.monotonic() - self.started))

    def check(self):
        if self.should_cancel is not None and self.should_cancel():
            self.stopped_by = "cancel"
        elif self.seconds is not None and self.remaining() <= 0:
            self.stopped_by = self.stopped_by or "timeout"
        if self.stopped_by:
            raise Stop

    @contextmanager
    def interruptible(self):
        previous = sys.gettrace()
        def trace(frame, event, arg):
            filename = frame.f_code.co_filename.replace("\\", "/").lower()
            if "/scipy/" not in filename and filename not in self.files:
                return None
            if time.monotonic() >= self.next_check:
                self.next_check = time.monotonic() + 0.02
                self.check()
            return trace
        try:
            self.check()
            sys.settrace(trace)
            yield
            self.check()
        finally:
            sys.settrace(previous)


def outcome(initial, final, *, converged, stopped_by, admissible=True):
    finite = initial is not None and final is not None and math.isfinite(initial) and math.isfinite(final)
    improved = bool(finite and final < initial - 1e-12 * max(1.0, abs(initial)))
    return {"improved": improved, "converged": bool(converged),
            "succeeded": bool(admissible and improved and converged and stopped_by is None)}


def checkpoint_interval(max_seconds: float) -> float:
    return min(max(float(max_seconds) / 10.0, 1.0), 60.0)


def stalled(previous: float | None, current: float | None, rel: float | None) -> bool:
    return rel is not None and previous is not None and current is not None and previous - current < rel * abs(previous)
