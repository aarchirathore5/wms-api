"""Domain errors and the API-wide error envelope.

Every error response produced by the API has the same shape, which keeps the
frontend's error handling to a single code path::

    {
      "error": {
        "code": "location_occupied",
        "message": "Location B2 already holds pallet PLT-01001.",
        "fields": {"location": ["Location B2 already holds pallet PLT-01001."]}
      }
    }

``fields`` is only present for field-level problems (HTTP 400, some 409s).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)

NON_FIELD_KEYS = frozenset({"non_field_errors", "detail"})


class DomainError(Exception):
    """A business-rule violation raised by the service layer.

    Services stay free of HTTP concerns: they raise these plain exceptions and
    :func:`api_exception_handler` translates them into responses. The same
    services can therefore be reused from management commands and tests.
    """

    status_code: ClassVar[int] = status.HTTP_409_CONFLICT
    code: ClassVar[str] = "conflict"
    default_message: ClassVar[str] = "The request conflicts with the current state."
    field: ClassVar[str | None] = None

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


def _flatten(detail: Any, prefix: str = "") -> dict[str, list[str]]:
    """Flatten DRF's nested error structure into ``{"a.b": ["msg", ...]}``."""
    if isinstance(detail, Mapping):
        flat: dict[str, list[str]] = {}
        for key, value in detail.items():
            flat.update(_flatten(value, f"{prefix}.{key}" if prefix else str(key)))
        return flat
    if isinstance(detail, Sequence) and not isinstance(detail, str):
        if all(not isinstance(item, (Mapping, list)) for item in detail):
            return {prefix: [str(item) for item in detail]}
        flat = {}
        for index, item in enumerate(detail):
            flat.update(_flatten(item, f"{prefix}.{index}"))
        return flat
    return {prefix: [str(detail)]}


def _envelope(code: str, message: str, fields: dict[str, list[str]] | None = None) -> dict:
    error: dict[str, Any] = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return {"error": error}


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if isinstance(exc, DomainError):
        fields = {exc.field: [exc.message]} if exc.field else None
        return Response(_envelope(exc.code, exc.message, fields), status=exc.status_code)

    # Let DRF build the response first: it already maps Http404/PermissionDenied
    # and sets headers such as WWW-Authenticate and Retry-After.
    response = drf_exception_handler(exc, context)

    if response is None:
        if settings.DEBUG:
            return None  # keep Django's debug traceback page during development
        logger.exception("Unhandled API error", exc_info=exc)
        return Response(
            _envelope("server_error", "Something went wrong on our side. Please try again."),
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if isinstance(exc, ValidationError):
        flat = _flatten(exc.detail) if isinstance(exc.detail, (Mapping, list)) else {}
        non_field = [msg for key in NON_FIELD_KEYS for msg in flat.pop(key, [])]
        message = non_field[0] if non_field else "Please correct the highlighted fields."
        response.data = _envelope("validation_error", message, flat or None)
        return response

    data = response.data if isinstance(response.data, Mapping) else {}
    detail = data.get("detail", getattr(exc, "detail", exc))
    # ``detail`` is an ErrorDetail carrying its code; this also covers Django's
    # Http404/PermissionDenied, which DRF converts without changing ``exc``.
    code = data.get("code") or getattr(detail, "code", None) or "error"
    message = str(detail)
    response.data = _envelope(str(code), message)
    return response
