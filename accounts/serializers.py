"""Request validation and response shapes for the accounts API.

Input and output serializers are deliberately separate classes: an input
serializer describes exactly what a client may send for one operation, so a
field such as ``is_active`` can never be mass-assigned through ``create``.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from accounts.models import User
from accounts.roles import ASSIGNABLE_ROLE_CHOICES, Capability


class UserSerializer(serializers.ModelSerializer):
    """Read model used by the admin user-management screens."""

    role_label = serializers.CharField(source="get_role_display", read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "role",
            "role_label",
            "is_active",
            "last_login",
            "date_joined",
        ]
        read_only_fields = fields


class CurrentUserSerializer(serializers.ModelSerializer):
    """The logged-in user, including the capabilities the UI gates on."""

    capabilities = serializers.SerializerMethodField()
    role_label = serializers.CharField(source="get_role_display", read_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "first_name", "last_name", "role", "role_label", "capabilities"]
        read_only_fields = fields

    def get_capabilities(self, user: User) -> list[Capability]:
        return sorted(user.capabilities)


def _validate_password_for(password: str, user: User) -> str:
    """Run Django's AUTH_PASSWORD_VALIDATORS and convert errors to DRF errors."""
    try:
        password_validation.validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError(list(exc.messages)) from exc
    return password


class UserCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(
        r"^[A-Za-z0-9_.-]{3,32}$",
        error_messages={
            "invalid": "Use 3-32 characters: letters, digits, underscore, dot or hyphen."
        },
    )
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLE_CHOICES)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)

    def validate_username(self, value: str) -> str:
        # Django's unique constraint is case-sensitive; "Alice" and "alice" would
        # both be accepted and confuse everyone at login time.
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("A user with this username already exists.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        candidate = User(
            username=attrs["username"],
            first_name=attrs.get("first_name", ""),
            last_name=attrs.get("last_name", ""),
        )
        try:
            _validate_password_for(attrs["password"], candidate)
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({"password": exc.detail}) from exc
        return attrs


class UserUpdateSerializer(serializers.Serializer):
    """PATCH payload. Every field is optional; omitted fields are left unchanged."""

    role = serializers.ChoiceField(choices=ASSIGNABLE_ROLE_CHOICES, required=False)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_password(self, value: str) -> str:
        return _validate_password_for(value, self.context["target_user"])


class LoginSerializer(TokenObtainPairSerializer):
    """Standard JWT pair plus the user profile, saving the UI a round trip."""

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        data = super().validate(attrs)
        data["user"] = CurrentUserSerializer(self.user).data
        return data


class TokenPairResponseSerializer(serializers.Serializer):
    """Documentation-only: describes the login response for the OpenAPI schema."""

    access = serializers.CharField()
    refresh = serializers.CharField()
    user = CurrentUserSerializer()


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()
