from __future__ import annotations

import pytest
from rest_framework.test import APIClient
from rest_framework.throttling import ScopedRateThrottle

from accounts.models import User
from accounts.roles import Role
from tests.conftest import PASSWORD

LOGIN, REFRESH, LOGOUT, ME, USERS = (
    "/api/v1/auth/login/",
    "/api/v1/auth/refresh/",
    "/api/v1/auth/logout/",
    "/api/v1/auth/me/",
    "/api/v1/users/",
)
NEW_PASSWORD = "Another-Strong-Pass-42"


def login(username: str, password: str = PASSWORD):
    return APIClient().post(LOGIN, {"username": username, "password": password}, format="json")


def bearer(access: str) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return client


class TestAuthentication:
    def test_login_returns_tokens_and_profile(self, technician):
        body = login("technician").json()
        assert {"access", "refresh", "user"} <= body.keys()
        assert body["user"]["capabilities"] == ["operate_stock"]

    @pytest.mark.parametrize(
        ("username", "password"), [("technician", "wrong-password-1"), ("ghost", PASSWORD)]
    )
    def test_bad_credentials_share_one_generic_error(self, technician, username, password):
        response = login(username, password)
        assert response.status_code == 401
        # Same message for unknown user and wrong password: no account enumeration.
        assert response.json()["error"]["message"].startswith("No active account")

    def test_refresh_rotates_and_old_refresh_token_is_rejected(self, technician):
        refresh = login("technician").json()["refresh"]
        rotated = APIClient().post(REFRESH, {"refresh": refresh}, format="json")
        assert rotated.status_code == 200 and rotated.json()["refresh"] != refresh

        reused = APIClient().post(REFRESH, {"refresh": refresh}, format="json")
        assert reused.status_code == 401

    def test_logout_revokes_refresh_token(self, technician):
        refresh = login("technician").json()["refresh"]
        assert APIClient().post(LOGOUT, {"refresh": refresh}, format="json").status_code == 204
        assert APIClient().post(REFRESH, {"refresh": refresh}, format="json").status_code == 401

    def test_logout_is_idempotent(self):
        assert APIClient().post(LOGOUT, {"refresh": "garbage"}, format="json").status_code == 204

    def test_login_is_rate_limited(self, technician, monkeypatch):
        # Pin the rate so the test is independent of LOGIN_THROTTLE_RATE in the environment.
        monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", {"login": "5/min"})
        statuses = [login("technician", "wrong-password-1").status_code for _ in range(6)]
        assert statuses[:5] == [401] * 5
        assert statuses[5] == 429
        assert login("technician").json()["error"]["code"] == "throttled"


class TestUserAdministration:
    def test_admin_creates_user_who_can_log_in(self, admin, client_for):
        response = client_for(admin).post(
            USERS,
            {
                "username": "new.tech",
                "password": NEW_PASSWORD,
                "role": "technician",
                "first_name": "Ana",
            },
        )
        assert response.status_code == 201, response.content
        assert response.json()["role"] == "technician"
        assert login("new.tech", NEW_PASSWORD).status_code == 200

    def test_admin_role_cannot_be_granted(self, admin, client_for):
        response = client_for(admin).post(
            USERS, {"username": "sneaky", "password": NEW_PASSWORD, "role": "admin"}
        )
        assert response.status_code == 400
        assert "role" in response.json()["error"]["fields"]

    def test_usernames_are_unique_case_insensitively(self, admin, technician, client_for):
        response = client_for(admin).post(
            USERS, {"username": "TECHNICIAN", "password": NEW_PASSWORD, "role": "auditor"}
        )
        assert response.status_code == 400
        assert "username" in response.json()["error"]["fields"]

    @pytest.mark.parametrize("password", ["short1!", "has a space in it 123", "123456789012345"])
    def test_password_policy(self, admin, client_for, password):
        response = client_for(admin).post(
            USERS, {"username": "weak", "password": password, "role": "auditor"}
        )
        assert response.status_code == 400
        assert "password" in response.json()["error"]["fields"]

    def test_change_role(self, admin, technician, client_for):
        response = client_for(admin).patch(f"{USERS}{technician.pk}/", {"role": "auditor"})
        assert response.status_code == 200
        technician.refresh_from_db()
        assert technician.role == Role.AUDITOR

    def test_role_change_applies_to_existing_tokens(self, admin, technician, client_for):
        tech_client = client_for(technician)
        client_for(admin).patch(f"{USERS}{technician.pk}/", {"role": "auditor"})
        # Role is read from the DB on every request, not baked into the token.
        assert tech_client.get(ME).json()["capabilities"] == ["view_dashboard"]

    def test_admin_accounts_are_protected(self, admin, make_user, client_for):
        other_admin = make_user(Role.ADMIN)
        client = client_for(admin)
        for response in (
            client.patch(f"{USERS}{other_admin.pk}/", {"is_active": False}),
            client.patch(f"{USERS}{admin.pk}/", {"role": "auditor"}),
            client.post(f"{USERS}{other_admin.pk}/set-password/", {"password": NEW_PASSWORD}),
        ):
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "protected_account"

    def test_deactivation_revokes_access_immediately(self, admin, technician, client_for):
        tokens = login("technician").json()
        response = client_for(admin).patch(f"{USERS}{technician.pk}/", {"is_active": False})
        assert response.status_code == 200 and response.json()["is_active"] is False

        assert bearer(tokens["access"]).get(ME).status_code == 401
        assert (
            APIClient().post(REFRESH, {"refresh": tokens["refresh"]}, format="json").status_code
            == 401
        )
        assert login("technician").status_code == 401

    def test_reactivation_restores_access(self, admin, technician, client_for):
        client = client_for(admin)
        client.patch(f"{USERS}{technician.pk}/", {"is_active": False})
        client.patch(f"{USERS}{technician.pk}/", {"is_active": True})
        assert login("technician").status_code == 200

    def test_password_reset_signs_user_out_everywhere(self, admin, technician, client_for):
        tokens = login("technician").json()
        response = client_for(admin).post(
            f"{USERS}{technician.pk}/set-password/", {"password": NEW_PASSWORD}
        )
        assert response.status_code == 204

        assert bearer(tokens["access"]).get(ME).status_code == 401
        assert (
            APIClient().post(REFRESH, {"refresh": tokens["refresh"]}, format="json").status_code
            == 401
        )
        assert login("technician").status_code == 401
        assert login("technician", NEW_PASSWORD).status_code == 200

    def test_no_delete_endpoint(self, admin, technician, client_for):
        response = client_for(admin).delete(f"{USERS}{technician.pk}/")
        assert response.status_code == 405
        assert User.objects.filter(pk=technician.pk).exists()

    def test_list_filters(self, admin, technician, auditor, client_for):
        body = client_for(admin).get(f"{USERS}?role=technician").json()
        assert [user["username"] for user in body["results"]] == ["technician"]
