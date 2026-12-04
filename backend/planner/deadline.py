from __future__ import annotations

import contextvars
import time
from collections.abc import Iterator
from contextlib import contextmanager

_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar("deadline", default=None)


@contextmanager
def budget(seconds: float) -> Iterator[None]:
    new = time.monotonic() + seconds
    current = _deadline.get()
    token = _deadline.set(new if current is None else min(current, new))
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining() -> float | None:
    d = _deadline.get()
    return None if d is None else d - time.monotonic()


def cap(timeout: float) -> float:
    r = remaining()
    return timeout if r is None else min(timeout, r)
