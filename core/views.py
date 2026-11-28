"""Unauthenticated operational endpoints (plain Django views, outside DRF auth)."""

from __future__ import annotations

import logging

from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


@never_cache
@require_GET
def health(request: HttpRequest) -> JsonResponse:
    """Readiness probe: 200 only when the database answers a trivial query."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        logger.exception("Health check failed: database unavailable")
        return JsonResponse({"status": "unavailable", "database": "down"}, status=503)
    return JsonResponse({"status": "ok", "database": "up"})


@require_GET
def service_index(request: HttpRequest) -> JsonResponse:
    return JsonResponse(
        {
            "service": "wms-api",
            "health": "/health/",
            "docs": "/api/docs/",
            "schema": "/api/schema/",
            "api": "/api/v1/",
        }
    )
