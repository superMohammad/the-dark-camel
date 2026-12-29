"""Job-scoped cleanup: plugins register a closer per job; the run worker frees them when the job ends."""

import atexit
import logging
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

type Closer = Callable[[], None]

_LOCK = threading.Lock()
_REGISTRY: dict[str, list[Closer]] = {}


def register(key: str, closer: Closer) -> None:
    with _LOCK:
        _REGISTRY.setdefault(key, []).append(closer)


def close(key: str) -> None:
    """Run and forget every closer for one job. Idempotent: a closer must tolerate a resource already gone."""
    with _LOCK:
        closers = _REGISTRY.pop(key, [])
    for closer in closers:
        try:
            closer()
        except Exception as error:
            log.exception("Job resource cleanup failed", extra={"job_key": key, "reason": str(error)})


def close_all() -> None:
    with _LOCK:
        keys = list(_REGISTRY)
    for key in keys:
        close(key)


atexit.register(close_all)
