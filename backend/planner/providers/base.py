from __future__ import annotations

import logging
import random
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

import httpx
from django.conf import settings

from .. import deadline
from ..errors import UpstreamError

log = logging.getLogger("planner.upstream")

_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            headers={"User-Agent": settings.PLANNER["USER_AGENT"], "Accept": "application/json"},
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            follow_redirects=False,
        )
    return _client


MIN_CALL_S = 1.0


def _transient(status: int) -> bool:
    return status == 429 or status >= 500


def request_json(
    provider: str,
    method: str,
    url: str,
    *,
    timeout: float,
    retries: int = 1,
    retry_on_429: bool = True,
    **kwargs: Any,
) -> Any:
    attempt = 0
    while True:
        attempt += 1
        allowed = deadline.cap(timeout)
        if allowed < MIN_CALL_S:
            log.warning("upstream_skipped", extra={"provider": provider, "reason": "deadline", "attempt": attempt})
            raise UpstreamError(provider, "deadline")
        start = time.perf_counter()
        status = None
        try:
            resp = client().request(method, url, timeout=allowed, **kwargs)
            status = resp.status_code
            elapsed = round((time.perf_counter() - start) * 1000, 1)
            log.info(
                "upstream_call",
                extra={"provider": provider, "status": status, "latency_ms": elapsed, "attempt": attempt},
            )
            if resp.is_success:
                try:
                    return resp.json()
                except ValueError as exc:
                    raise UpstreamError(provider, "bad_json", status) from exc
            if _transient(status) and attempt <= retries and (status != 429 or retry_on_429):
                _backoff()
                continue
            body = None
            with suppress(ValueError):
                body = resp.json()
            raise UpstreamError(provider, "http", status, body if isinstance(body, dict) else None)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            elapsed = round((time.perf_counter() - start) * 1000, 1)
            reason = "timeout" if isinstance(exc, httpx.TimeoutException) else "network"
            log.warning(
                "upstream_call_failed",
                extra={"provider": provider, "reason": reason, "latency_ms": elapsed, "attempt": attempt},
            )
            if reason == "network" and attempt <= retries:
                _backoff()
                continue
            raise UpstreamError(provider, reason) from exc


def _backoff() -> None:
    time.sleep(random.uniform(0.2, 0.45))


@contextmanager
def parsing(provider: str) -> Iterator[None]:
    try:
        yield
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        log.warning("upstream_bad_response", extra={"provider": provider, "error": type(exc).__name__})
        raise UpstreamError(provider, "bad_response") from exc
