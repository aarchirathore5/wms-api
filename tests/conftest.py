from __future__ import annotations

from collections.abc import Callable

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User
from accounts.roles import Role

PASSWORD = "Correct-Horse-Battery-9"


@pytest.fixture(autouse=True)
def _fast_password_hashing(settings) -> None:
    # PBKDF2 is deliberately slow; tests don't need that protection.
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def _db(db: None) -> None:
    """Every test in this suite talks to the database."""


@pytest.fixture(autouse=True)
def _isolated_cache() -> None:
    # Throttle counters live in the cache; never let one test's logins throttle another's.
    cache.clear()


@pytest.fixture
def make_user() -> Callable[..., User]:
    counter = 0

    def factory(
        role: Role = Role.TECHNICIAN, *, username: str | None = None, **extra: object
    ) -> User:
        nonlocal counter
        counter += 1
        user = User(username=username or f"{role}-{counter}", role=role, **extra)
        user.set_password(PASSWORD)
        user.save()
        return user

    return factory


@pytest.fixture
def admin(make_user: Callable[..., User]) -> User:
    return make_user(Role.ADMIN, username="admin")


@pytest.fixture
def auditor(make_user: Callable[..., User]) -> User:
    return make_user(Role.AUDITOR, username="auditor")


@pytest.fixture
def technician(make_user: Callable[..., User]) -> User:
    return make_user(Role.TECHNICIAN, username="technician")


@pytest.fixture
def client_for() -> Callable[[User | None], APIClient]:
    """An API client authenticated with a *real* JWT, exercising the full auth stack."""

    def factory(user: User | None) -> APIClient:
        client = APIClient()
        if user is not None:
            token = RefreshToken.for_user(user).access_token
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return client

    return factory


@pytest.fixture
def load_payload() -> Callable[..., dict[str, object]]:
    def factory(**overrides: object) -> dict[str, object]:
        return {
            "pallet_number": "PLT-T1",
            "barcode": "BC-0001",
            "product_name": "Test widgets",
            "quantity": 10,
            "location": "B2",
            **overrides,
        }

    return factory
