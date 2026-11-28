"""Idempotent provisioning of the three demo accounts from ``EVAL_*`` variables.

There is deliberately no default password: if a password variable is missing
the account is skipped with a warning rather than created with a guessable
credential.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from django.contrib.auth.password_validation import MinimumLengthValidator, validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from accounts.roles import Role
from accounts.validators import PasswordPolicyValidator


@dataclass(frozen=True, slots=True)
class DemoAccountSpec:
    role: Role
    default_username: str
    env_prefix: str

    @property
    def username_var(self) -> str:
        return f"{self.env_prefix}_USERNAME"

    @property
    def password_var(self) -> str:
        return f"{self.env_prefix}_PASSWORD"


DEMO_ACCOUNTS: Final = (
    DemoAccountSpec(Role.ADMIN, "demo_admin", "EVAL_ADMIN"),
    DemoAccountSpec(Role.AUDITOR, "demo_auditor", "EVAL_AUDITOR"),
    DemoAccountSpec(Role.TECHNICIAN, "demo_technician", "EVAL_TECHNICIAN"),
)

# The brief's password rule (12-128 chars, no whitespace). Django's similarity /
# common-password validators are intentionally *not* applied here: the
# evaluator chooses these passwords and they must be accepted as long as they
# follow the published rule.
_DEMO_PASSWORD_VALIDATORS: Final = (MinimumLengthValidator(12), PasswordPolicyValidator())


class Outcome(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class DemoAccountResult:
    username: str
    role: Role
    outcome: Outcome
    detail: str = ""


class DemoAccountError(Exception):
    pass


def _ensure_account(spec: DemoAccountSpec, environ: Mapping[str, str]) -> DemoAccountResult:
    username = (environ.get(spec.username_var) or "").strip() or spec.default_username
    password = environ.get(spec.password_var) or ""
    if not password:
        return DemoAccountResult(
            username, spec.role, Outcome.SKIPPED, f"{spec.password_var} is not set"
        )

    user = User.objects.filter(username=username).first()
    created = user is None
    user = user or User(username=username)

    try:
        validate_password(password, user, password_validators=_DEMO_PASSWORD_VALIDATORS)
    except ValidationError as exc:
        raise DemoAccountError(f"{spec.password_var}: {' '.join(exc.messages)}") from exc

    is_admin = spec.role == Role.ADMIN
    desired = {"role": spec.role, "is_active": True, "is_staff": is_admin, "is_superuser": is_admin}
    changed = [field for field, value in desired.items() if getattr(user, field) != value]
    for field in changed:
        setattr(user, field, desired[field])

    # Only re-hash when the password actually changed: re-hashing an unchanged
    # password would needlessly revoke the account's existing sessions.
    if created or not user.check_password(password):
        user.set_password(password)
        changed.append("password")

    if created:
        user.save()
        return DemoAccountResult(username, spec.role, Outcome.CREATED)
    if changed:
        user.save(update_fields=changed)
        return DemoAccountResult(username, spec.role, Outcome.UPDATED, ", ".join(changed))
    return DemoAccountResult(username, spec.role, Outcome.UNCHANGED)


@transaction.atomic
def ensure_demo_accounts(environ: Mapping[str, str] | None = None) -> list[DemoAccountResult]:
    env = os.environ if environ is None else environ
    return [_ensure_account(spec, env) for spec in DEMO_ACCOUNTS]
