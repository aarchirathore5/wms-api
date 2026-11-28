from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError

MAX_PASSWORD_LENGTH = 128


class PasswordPolicyValidator:
    """Passwords must not contain whitespace and must be at most 128 characters.

    Plugged into ``AUTH_PASSWORD_VALIDATORS`` alongside Django's built-in
    validators (minimum length 12, common-password list, ...), so the same policy
    applies to the API, the Django admin and the ``seed_demo`` command.
    """

    def validate(self, password: str, user: Any = None) -> None:
        if any(char.isspace() for char in password):
            raise ValidationError("Password must not contain spaces.", code="password_whitespace")
        if len(password) > MAX_PASSWORD_LENGTH:
            raise ValidationError(
                f"Password must be at most {MAX_PASSWORD_LENGTH} characters.",
                code="password_too_long",
            )

    def get_help_text(self) -> str:
        return (
            "Your password must not contain spaces and must be at most "
            f"{MAX_PASSWORD_LENGTH} characters."
        )
