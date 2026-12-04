from __future__ import annotations

import contextlib
import time

from django.core.cache import cache


def reserve(name: str, limits: dict[int, int], n: int = 1) -> bool:
    now = int(time.time())
    taken: list[str] = []
    for window, limit in limits.items():
        key = f"q:{name}:{window}:{now // window}"
        cache.add(key, 0, window + 60)
        try:
            used = cache.incr(key, n)
        except ValueError:
            cache.set(key, n, window + 60)
            used = n
        taken.append(key)
        if used > limit:
            # Nothing is called: give every window its share back, or refused
            # attempts would keep a window full and count against the others.
            for k in taken:
                with contextlib.suppress(ValueError):
                    cache.decr(k, n)
            return False
    return True
