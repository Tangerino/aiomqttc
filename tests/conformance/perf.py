"""Portable performance instrumentation for the device under test (DUT).

Runs unchanged on CPython, the MicroPython unix port and MicroPython boards.
Only running statistics are kept (count, sum, min, max), so memory use on a
small board does not grow with the number of samples.
"""

import gc
import sys
import time

try:
    ticks_us = time.ticks_us
    ticks_diff = time.ticks_diff
except AttributeError:  # CPython

    def ticks_us():
        return time.perf_counter_ns() // 1000

    def ticks_diff(a, b):
        return a - b


def mem_alloc():
    """Heap bytes in use, or None where the runtime cannot tell (CPython)."""
    try:
        return gc.mem_alloc()
    except AttributeError:
        return None


def mem_free():
    try:
        return gc.mem_free()
    except AttributeError:
        return None


def platform_info():
    info = {
        "implementation": sys.implementation.name,
        "version": ".".join(str(x) for x in sys.implementation.version[:3]),
        "platform": sys.platform,
    }
    try:
        import os

        info["machine"] = os.uname().machine
    except Exception:
        pass
    return info


class Perf:
    """Collects the duration of named operations, in microseconds.

    Also carries the verdicts only the client side can give, such as whether
    a message arrived intact: ``checks`` is a list of [id, ok, detail].
    """

    def __init__(self):
        self.ops = {}
        self.checks = []

    def check(self, req, ok, detail=""):
        self.checks.append([req, bool(ok), "" if ok else detail])
        return ok

    def start(self):
        return ticks_us()

    def stop(self, op, t0):
        dt = ticks_diff(ticks_us(), t0)
        s = self.ops.get(op)
        if s is None:
            self.ops[op] = [1, dt, dt, dt]  # n, sum, min, max
        else:
            s[0] += 1
            s[1] += dt
            if dt < s[2]:
                s[2] = dt
            if dt > s[3]:
                s[3] = dt
        return dt

    def summary(self):
        out = {}
        for op, s in self.ops.items():
            out[op] = {
                "n": s[0],
                "avg_us": s[1] // s[0],
                "min_us": s[2],
                "max_us": s[3],
            }
        return out
