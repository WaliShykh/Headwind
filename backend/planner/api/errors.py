from __future__ import annotations

import logging

from django.http import Http404
from rest_framework import exceptions as drf
from rest_framework.response import Response

from ..errors import AppError, UpstreamError
from ..logging import request_id_var
from .parsers import PayloadTooLarge

log = logging.getLogger("planner.api")


def envelope(status: int, code: str, message: str, details=None, headers=None) -> Response:
    body = {"error": {"code": code, "message": message, "request_id": request_id_var.get()}}
    if details:
        body["error"]["details"] = details
    response = Response(body, status=status, headers=headers)
    # Logged once here (with the request id); stop django.request logging a
    # second, context-free line for every handled 5xx.
    response._has_been_logged = True
    return response


def _cause(exc: BaseException) -> dict:
    cause = exc.__cause__
    if isinstance(cause, UpstreamError):
        return {"provider": cause.provider, "reason": cause.reason, "upstream_status": cause.status}
    return {}


def exception_handler(exc, context):
    if isinstance(exc, AppError):
        # Expected, self-correcting conditions (bad input, quota, busy) are
        # warnings; an upstream outage or a bug is an error.
        expected = exc.status < 500 or getattr(exc, "retry_after", None)
        level = logging.WARNING if expected else logging.ERROR
        log.log(level, "app_error", extra={"code": exc.code, "status": exc.status, **_cause(exc)})
        retry = getattr(exc, "retry_after", None)
        return envelope(exc.status, exc.code, exc.message, exc.details, {"Retry-After": str(retry)} if retry else None)
    if isinstance(exc, drf.ValidationError):
        return envelope(422, "VALIDATION_ERROR", "Some fields are invalid.", exc.detail)
    if isinstance(exc, drf.Throttled):
        wait = int(exc.wait or 1)
        return envelope(
            429, "RATE_LIMITED", f"Too many requests. Try again in {wait}s.", headers={"Retry-After": str(wait)}
        )
    if isinstance(exc, PayloadTooLarge):
        return envelope(413, "PAYLOAD_TOO_LARGE", "Request body is too large.")
    if isinstance(exc, drf.ParseError):
        return envelope(400, "BAD_REQUEST", "Request body must be valid JSON.")
    if isinstance(exc, drf.UnsupportedMediaType):
        return envelope(415, "UNSUPPORTED_MEDIA_TYPE", "Send application/json.")
    if isinstance(exc, drf.MethodNotAllowed):
        return envelope(405, "METHOD_NOT_ALLOWED", "Method not allowed.")
    if isinstance(exc, (Http404, drf.NotFound)):
        return envelope(404, "NOT_FOUND", "Not found.")
    if isinstance(exc, drf.APIException):
        return envelope(exc.status_code, "BAD_REQUEST", str(exc.detail))
    log.exception("unhandled_error")
    return envelope(500, "INTERNAL", "Something went wrong. Quote the request id if you report this.")
