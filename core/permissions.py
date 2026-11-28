"""Declarative, capability-based authorization for DRF views.

Roles are mapped to capabilities in exactly one place (``accounts.roles``).
Views declare *what* they require, never *which roles* may call them::

    class PalletViewSet(...):
        required_capabilities = {"create": Capability.OPERATE_STOCK}

    class DashboardSummaryView(APIView):
        required_capability = Capability.VIEW_DASHBOARD

This permission is installed globally (see ``REST_FRAMEWORK`` settings), so a
new view is protected the moment it declares a capability, and the frontend
gates its UI on the same capability list returned by ``/auth/me/``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from rest_framework.permissions import BasePermission

from accounts.roles import Capability

if TYPE_CHECKING:
    # Type-only imports: DRF imports DEFAULT_PERMISSION_CLASSES while
    # ``rest_framework.views`` is still initialising, so importing it at runtime
    # here would be circular.
    from rest_framework.request import Request
    from rest_framework.views import APIView


def required_capability_for(view: APIView, request: Request) -> Capability | None:
    per_action: Mapping[str, Capability] = getattr(view, "required_capabilities", {})
    # ViewSets expose ``action`` ("list", "create", "unload", ...); plain APIViews
    # fall back to the lower-cased HTTP method ("get", "post", ...).
    action = getattr(view, "action", None) or request.method.lower()
    return per_action.get(action, getattr(view, "required_capability", None))


class CapabilityPermission(BasePermission):
    message = "You do not have permission to perform this action."

    def has_permission(self, request: Request, view: APIView) -> bool:
        capability = required_capability_for(view, request)
        if capability is None:
            return True
        has_capability = getattr(request.user, "has_capability", None)
        if callable(has_capability) and has_capability(capability):
            return True
        # DRF instantiates permissions per request, so a per-instance message is safe.
        self.message = f"Your role does not allow this action (requires '{capability}')."
        return False
