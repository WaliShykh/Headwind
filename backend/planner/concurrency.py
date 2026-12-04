from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterable
from concurrent.futures import Executor
from typing import TypeVar

T = TypeVar("T")
R = TypeVar("R")


def map_with_context(pool: Executor, fn: Callable[[T], R], items: Iterable[T]) -> list[R]:
    futures = [pool.submit(contextvars.copy_context().run, fn, item) for item in items]
    return [f.result() for f in futures]
