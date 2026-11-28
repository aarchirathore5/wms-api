"""Role x endpoint matrix: the backend, not just the UI, enforces every rule in the brief."""

from __future__ import annotations

import pytest

from accounts.roles import Role

OK, BAD_REQUEST, UNAUTHORIZED, FORBIDDEN = 200, 400, 401, 403

# (method, url, {role: expected status}). An empty POST body yields 400 for
# allowed roles, which proves the request got past authorization.
MATRIX = [
    ("get", "/api/v1/locations/", {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: OK}),
    ("get", "/api/v1/locations/b2/", {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: OK}),
    ("get", "/api/v1/pallets/", {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: OK}),
    ("get", "/api/v1/shuttles/", {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: OK}),
    ("get", "/api/v1/auth/me/", {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: OK}),
    (
        "get",
        "/api/v1/dashboard/summary/",
        {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: FORBIDDEN},
    ),
    (
        "get",
        "/api/v1/dashboard/occupancy-history/",
        {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: FORBIDDEN},
    ),
    ("get", "/api/v1/movements/", {Role.ADMIN: OK, Role.AUDITOR: OK, Role.TECHNICIAN: FORBIDDEN}),
    (
        "get",
        "/api/v1/users/",
        {Role.ADMIN: OK, Role.AUDITOR: FORBIDDEN, Role.TECHNICIAN: FORBIDDEN},
    ),
    (
        "post",
        "/api/v1/users/",
        {Role.ADMIN: BAD_REQUEST, Role.AUDITOR: FORBIDDEN, Role.TECHNICIAN: FORBIDDEN},
    ),
    (
        "post",
        "/api/v1/pallets/",
        {Role.ADMIN: BAD_REQUEST, Role.AUDITOR: FORBIDDEN, Role.TECHNICIAN: BAD_REQUEST},
    ),
]

CASES = [
    pytest.param(method, url, role, expected, id=f"{role}-{method}-{url}")
    for method, url, expectations in MATRIX
    for role, expected in expectations.items()
]


@pytest.mark.parametrize(("method", "url", "role", "expected"), CASES)
def test_role_matrix(make_user, client_for, method, url, role, expected):
    client = client_for(make_user(role))
    response = getattr(client, method)(url, {}, format="json")
    assert response.status_code == expected, response.content


@pytest.mark.parametrize(("method", "url"), [(m, u) for m, u, _ in MATRIX])
def test_anonymous_requests_are_rejected(client_for, method, url):
    response = getattr(client_for(None), method)(url, {}, format="json")
    assert response.status_code == UNAUTHORIZED
    assert response.json()["error"]["code"] == "not_authenticated"


def test_auditor_cannot_unload(auditor, technician, client_for, load_payload):
    pallet_id = client_for(technician).post("/api/v1/pallets/", load_payload()).json()["id"]
    response = client_for(auditor).post(f"/api/v1/pallets/{pallet_id}/unload/")
    assert response.status_code == FORBIDDEN
    assert "operate_stock" in response.json()["error"]["message"]


def test_me_exposes_capabilities_for_ui_gating(make_user, client_for):
    body = client_for(make_user(Role.AUDITOR)).get("/api/v1/auth/me/").json()
    assert body["role"] == "auditor"
    assert body["capabilities"] == ["view_dashboard"]


def test_deactivated_user_loses_capabilities(make_user):
    user = make_user(Role.ADMIN, is_active=False)
    assert user.capabilities == frozenset()
