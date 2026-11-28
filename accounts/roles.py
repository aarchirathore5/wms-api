"""Roles, capabilities and the single mapping between them.

Authorization questions are always phrased as capabilities ("may this user
operate stock?") rather than role checks ("is this user a technician or an
admin?"). Adding a role or re-shaping a role's responsibilities is then a
one-line change here, and the frontend picks it up via ``/auth/me/``.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from django.db import models


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    AUDITOR = "auditor", "Auditor"
    TECHNICIAN = "technician", "Technician"


class Capability(StrEnum):
    MANAGE_USERS = "manage_users"
    OPERATE_STOCK = "operate_stock"
    VIEW_DASHBOARD = "view_dashboard"


ROLE_CAPABILITIES: Final[Mapping[str, frozenset[Capability]]] = MappingProxyType(
    {
        Role.ADMIN: frozenset(Capability),  # every capability
        Role.AUDITOR: frozenset({Capability.VIEW_DASHBOARD}),  # read-only
        Role.TECHNICIAN: frozenset({Capability.OPERATE_STOCK}),
    }
)

#: Roles an admin may grant through the API. Admin accounts are provisioned
#: out-of-band (``seed_demo`` / ``createsuperuser``), so a compromised admin
#: session cannot mint further admins through the UI.
ASSIGNABLE_ROLES: Final = (Role.AUDITOR, Role.TECHNICIAN)
ASSIGNABLE_ROLE_CHOICES: Final = [(role.value, role.label) for role in ASSIGNABLE_ROLES]
