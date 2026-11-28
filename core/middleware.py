from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from django.utils.cache import patch_cache_control, patch_vary_headers


class ApiCacheControlMiddleware:
    """Mark API responses as private and always-revalidate.

    Combined with ``ConditionalGetMiddleware`` (ETags) this makes the UI's
    polling cheap: the browser revalidates every poll, and an unchanged map is
    answered with an empty ``304 Not Modified`` instead of the full JSON body.
    ``Vary: Authorization`` keeps any intermediary from mixing up users.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        if request.path.startswith("/api/v1/") and not response.has_header("Cache-Control"):
            patch_cache_control(response, private=True, no_cache=True)
            patch_vary_headers(response, ["Authorization"])
        return response
