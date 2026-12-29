import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class Stopped(Exception):
    """The user pressed Stop."""


class CancelToken:
    """Lets another thread interrupt blocking work: a socket read or a subprocess."""

    def __init__(self) -> None:
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._aborts: list[Callable[[], None]] = []

    def cancel(self) -> None:
        with self._lock:
            self._stopped.set()
            aborts = list(self._aborts)
        for abort in aborts:
            abort()

    @property
    def cancelled(self) -> bool:
        return self._stopped.is_set()

    def check(self) -> None:
        if self.cancelled:
            raise Stopped("stopped by the user")

    def wait(self, seconds: float) -> None:
        self._stopped.wait(seconds)
        self.check()

    @contextmanager
    def aborting(self, abort: Callable[[], None]) -> Iterator[None]:
        with self._lock:
            self._aborts.append(abort)
        try:
            if self.cancelled:
                abort()
            yield
        finally:
            with self._lock:
                self._aborts.remove(abort)


class Budget:
    """The job-deadline of a run, which another thread may move while the run is working.

    The deadline is a time.monotonic() value, or None for no limit, so it is unaffected by system-clock
    adjustments. The running step reads it once per turn, so a change through the API takes effect at the
    next turn boundary.
    """

    def __init__(self, deadline: float | None) -> None:
        self._lock = threading.Lock()
        self._deadline = deadline

    @property
    def deadline(self) -> float | None:
        with self._lock:
            return self._deadline

    def move_to(self, deadline: float | None) -> None:
        with self._lock:
            self._deadline = deadline
