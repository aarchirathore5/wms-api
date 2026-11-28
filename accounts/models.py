from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models

from accounts.roles import ROLE_CAPABILITIES, Capability, Role


class UserManager(DjangoUserManager):
    """Django's user manager; superusers created with ``createsuperuser`` get the admin role."""

    def create_superuser(
        self, username: str, email: str | None = None, password: str | None = None, **extra: Any
    ) -> User:
        extra.setdefault("role", Role.ADMIN)
        return super().create_superuser(username, email, password, **extra)


class User(AbstractUser):
    """Application user. Authorization is driven by ``role`` (see accounts.roles)."""

    # Least privilege by default: a user created without an explicit role is read-only.
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.AUDITOR)

    objects = UserManager()

    class Meta:
        ordering = ["username"]
        constraints = [
            # Choices are only enforced by forms/serializers; this enforces them in the DB.
            models.CheckConstraint(
                condition=models.Q(role__in=Role.values), name="user_role_valid"
            ),
        ]

    @property
    def capabilities(self) -> frozenset[Capability]:
        if not self.is_active:
            return frozenset()
        return ROLE_CAPABILITIES.get(self.role, frozenset())

    def has_capability(self, capability: Capability) -> bool:
        return capability in self.capabilities

    @property
    def is_admin_role(self) -> bool:
        return self.role == Role.ADMIN
