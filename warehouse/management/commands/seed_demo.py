"""``python manage.py seed_demo`` - safe to run any number of times.

* creates/updates the three demo accounts from ``EVAL_*`` environment variables
* makes sure the shuttle exists
* generates reproducible sample history once (skipped if already present)

Nothing is ever deleted. See ``reset_sample_data`` for the destructive variant.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from accounts.demo import DemoAccountError, Outcome, ensure_demo_accounts
from accounts.models import User
from accounts.roles import Role
from warehouse.models import Shuttle, ShuttleStatus
from warehouse.sample_data import DEFAULT_SEED, ensure_sample_history


class Command(BaseCommand):
    help = "Idempotently create demo accounts, the shuttle and 7-day sample history."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--skip-history", action="store_true", help="Only provision accounts and the shuttle."
        )
        parser.add_argument(
            "--seed", type=int, default=DEFAULT_SEED, help="Random seed for the sample history."
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        try:
            results = ensure_demo_accounts()
        except DemoAccountError as exc:
            raise CommandError(str(exc)) from exc

        for result in results:
            line = f"  {result.role.label:<10} {result.username:<20} {result.outcome}"
            if result.outcome is Outcome.SKIPPED:
                self.stdout.write(self.style.WARNING(f"{line} ({result.detail})"))
            else:
                self.stdout.write(f"{line} {result.detail}".rstrip())

        shuttle, created = Shuttle.objects.get_or_create(
            identifier="SH-01", defaults={"status": ShuttleStatus.IDLE, "battery_percent": 87}
        )
        self.stdout.write(
            f"  Shuttle    {shuttle.identifier:<20} {'created' if created else 'present'}"
        )

        if options["skip_history"]:
            return
        technician = (
            User.objects.filter(role=Role.TECHNICIAN, is_active=True).order_by("pk").first()
        )
        history = ensure_sample_history(actor=technician, seed=options["seed"])
        if history.created:
            self.stdout.write(
                self.style.SUCCESS(
                    f"  History    {history.pallets} pallets, {history.movements} movements, "
                    f"{history.in_stock} in stock now"
                )
            )
        else:
            self.stdout.write(f"  History    skipped ({history.reason})")
