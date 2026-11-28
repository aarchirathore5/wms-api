from __future__ import annotations

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.demo import DemoAccountError, Outcome, ensure_demo_accounts
from accounts.models import User
from accounts.roles import Role
from warehouse.models import Location, Movement, Pallet, Shuttle

ENV = {
    "EVAL_ADMIN_USERNAME": "eval_admin",
    "EVAL_ADMIN_PASSWORD": "Admin-Pass-0001",
    "EVAL_AUDITOR_PASSWORD": "Auditor-Pass-0002",
    "EVAL_TECHNICIAN_PASSWORD": "Technician-Pass-0003",
}


class TestDemoAccounts:
    def test_creates_accounts_from_environment(self):
        results = ensure_demo_accounts(ENV)
        assert [r.outcome for r in results] == [Outcome.CREATED] * 3
        admin = User.objects.get(username="eval_admin")  # username override honoured
        assert (
            admin.role == Role.ADMIN
            and admin.is_staff
            and admin.check_password(ENV["EVAL_ADMIN_PASSWORD"])
        )
        assert User.objects.get(username="demo_auditor").role == Role.AUDITOR
        assert User.objects.get(username="demo_technician").role == Role.TECHNICIAN

    def test_is_idempotent_and_does_not_rehash(self):
        ensure_demo_accounts(ENV)
        hashes = dict(User.objects.values_list("username", "password"))
        results = ensure_demo_accounts(ENV)
        assert [r.outcome for r in results] == [Outcome.UNCHANGED] * 3
        assert dict(User.objects.values_list("username", "password")) == hashes
        assert User.objects.count() == 3

    def test_repairs_drifted_accounts(self):
        ensure_demo_accounts(ENV)
        User.objects.filter(username="demo_auditor").update(role=Role.TECHNICIAN, is_active=False)
        changed = {**ENV, "EVAL_TECHNICIAN_PASSWORD": "Rotated-Pass-0004"}

        results = {r.username: r for r in ensure_demo_accounts(changed)}

        assert results["demo_auditor"].outcome is Outcome.UPDATED
        auditor = User.objects.get(username="demo_auditor")
        assert auditor.role == Role.AUDITOR and auditor.is_active
        assert User.objects.get(username="demo_technician").check_password("Rotated-Pass-0004")

    def test_missing_password_skips_without_default(self):
        env = {k: v for k, v in ENV.items() if k != "EVAL_AUDITOR_PASSWORD"}
        results = {r.role: r for r in ensure_demo_accounts(env)}
        assert results[Role.AUDITOR].outcome is Outcome.SKIPPED
        assert not User.objects.filter(username="demo_auditor").exists()

    @pytest.mark.parametrize("password", ["short", "has whitespace 123"])
    def test_rejects_passwords_outside_published_rule(self, password):
        with pytest.raises(DemoAccountError):
            ensure_demo_accounts({**ENV, "EVAL_ADMIN_PASSWORD": password})

    def test_accepts_any_password_following_the_rule(self):
        # Similar-to-username / common passwords are still valid per the brief's rule.
        ensure_demo_accounts({**ENV, "EVAL_ADMIN_PASSWORD": "eval_admin_password"})
        assert User.objects.get(username="eval_admin").check_password("eval_admin_password")


class TestSeedCommand:
    def test_full_seed_twice_creates_no_duplicates(self, monkeypatch):
        for key, value in ENV.items():
            monkeypatch.setenv(key, value)
        call_command("seed_demo")
        counts = (User.objects.count(), Pallet.objects.count(), Movement.objects.count())
        call_command("seed_demo")
        assert (User.objects.count(), Pallet.objects.count(), Movement.objects.count()) == counts
        assert counts[1] > 0 and Shuttle.objects.count() == 1

    def test_reset_requires_matching_database_name(self):
        with pytest.raises(CommandError, match="Refusing to reset"):
            call_command("reset_sample_data", confirm_database="some-other.sqlite3")


class TestReferenceData:
    def test_grid_migration(self):
        assert Location.objects.count() == 25
        assert list(Location.objects.exclude(kind="storage").values_list("code", flat=True)) == [
            "A1"
        ]
        assert Location.objects.storage().count() == 24


class TestCore:
    def test_health_is_public(self, client):
        response = client.get("/health/")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "database": "up"}

    def test_api_responses_support_conditional_get(self, technician, client_for):
        api = client_for(technician)
        first = api.get("/api/v1/locations/")
        assert "private" in first["Cache-Control"] and first.has_header("ETag")
        second = api.get("/api/v1/locations/", HTTP_IF_NONE_MATCH=first["ETag"])
        assert second.status_code == 304
