"""Write-side business logic for user administration.

Views validate input shape (serializers) and then delegate here. Keeping the
rules in plain functions means they are enforced identically by the API, the
management commands and the tests.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from accounts.exceptions import ProtectedAccount, RoleNotAssignable
from accounts.models import User
from accounts.roles import ASSIGNABLE_ROLES, Role

logger = logging.getLogger(__name__)


def revoke_sessions(user: User) -> int:
    """Blacklist every live refresh token of ``user``; returns how many were revoked.

    Access tokens are short-lived and additionally invalidated by
    ``CHECK_USER_IS_ACTIVE`` (deactivation) and ``CHECK_REVOKE_TOKEN`` (password
    change), so revoking refresh tokens closes the remaining window.
    """
    live_tokens = OutstandingToken.objects.filter(
        user=user, blacklistedtoken__isnull=True, expires_at__gt=timezone.now()
    )
    revoked = BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in live_tokens], ignore_conflicts=True
    )
    return len(revoked)


def _ensure_manageable(user: User) -> None:
    if user.is_admin_role:
        raise ProtectedAccount()


def _ensure_assignable(role: str) -> None:
    if role not in ASSIGNABLE_ROLES:
        raise RoleNotAssignable()


@transaction.atomic
def create_user(
    *, username: str, password: str, role: Role, first_name: str = "", last_name: str = ""
) -> User:
    _ensure_assignable(role)
    user = User(username=username, role=role, first_name=first_name, last_name=last_name)
    user.set_password(password)
    user.save()
    logger.info("User %s created with role %s", username, role)
    return user


@transaction.atomic
def update_user(
    user: User,
    *,
    role: Role | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    is_active: bool | None = None,
) -> User:
    """Apply a partial update. ``None`` means "leave unchanged"."""
    _ensure_manageable(user)
    changed: list[str] = []

    if role is not None and role != user.role:
        _ensure_assignable(role)
        user.role = role
        changed.append("role")
    for field, value in (("first_name", first_name), ("last_name", last_name)):
        if value is not None and value != getattr(user, field):
            setattr(user, field, value)
            changed.append(field)
    if is_active is not None and is_active != user.is_active:
        user.is_active = is_active
        changed.append("is_active")

    if changed:
        user.save(update_fields=changed)
    if "is_active" in changed and not user.is_active:
        # Removing access must take effect immediately, not when tokens expire.
        revoke_sessions(user)
    return user


@transaction.atomic
def set_user_password(user: User, password: str) -> None:
    _ensure_manageable(user)
    user.set_password(password)
    user.save(update_fields=["password"])
    revoke_sessions(user)
