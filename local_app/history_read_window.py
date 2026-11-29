"""Bounded read leases while a synchronous history transaction waits for disk.

The writer retains LocalApp.lock for the whole transaction. A lease therefore
protects already-loaded, unrelated task state without changing write ordering.
Lease callers must not acquire LocalApp.lock or perform storage I/O, and must
finish copying/encoding their response before releasing the lease.
"""
from contextlib import contextmanager
import threading
import time


class HistoryReadWindow:
    MAX_READERS = 4
    MAX_TOUCHES = 32

    def __init__(self):
        self.condition = threading.Condition()
        self.accepting = False
        self.writing_sid = None
        self.readers = 0
        self.touches = {}

    @contextmanager
    def writing(self, sid, *, enabled=True):
        """Caller owns app.lock; close admission before draining existing leases."""
        touches = {}
        if not enabled:
            yield touches
            return
        with self.condition:
            if self.accepting or self.readers:
                raise RuntimeError('History read window cannot be nested')
            self.writing_sid = sid
            self.touches = touches
            self.accepting = True
        try:
            yield touches
        finally:
            with self.condition:
                self.accepting = False
                while self.readers:
                    self.condition.wait()
                self.writing_sid = None
                self.touches = {}

    def acquire(self, sid):
        with self.condition:
            if (not self.accepting or sid == self.writing_sid
                    or self.readers >= self.MAX_READERS):
                return False
            self.readers += 1
            return True

    def touch(self, sid):
        """Record successful session views; writer applies LRU touches on exit."""
        with self.condition:
            if sid not in self.touches and len(self.touches) >= self.MAX_TOUCHES:
                return False
            self.touches[sid] = time.monotonic()
            return True

    def release(self):
        with self.condition:
            self.readers -= 1
            if self.readers == 0:
                self.condition.notify_all()
