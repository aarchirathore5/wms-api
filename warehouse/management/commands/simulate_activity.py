"""``python manage.py simulate_activity`` - a few sample loads/unloads, right now.

Meant for the hosted demo only: a scheduled GitHub Actions workflow
(``.github/workflows/demo-activity.yml``) runs it a few times a day so the
7-day occupancy chart keeps changing after the seeded history has scrolled
out of the window. Local evaluation does not need it.
"""

from __future__ import annotations

import random
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from warehouse.sample_data import simulate_activity


class Command(BaseCommand):
    help = "Perform a few sample loads/unloads now (keeps the hosted demo's chart current)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--operations", type=int, default=3, choices=range(1, 11))
        parser.add_argument("--seed", type=int, default=None, help="Optional, for repeatability.")

    def handle(self, *args: Any, **options: Any) -> None:
        result = simulate_activity(
            operations=options["operations"], rng=random.Random(options["seed"])
        )
        for line in result.loaded:
            self.stdout.write(f"  Loaded   {line}")
        for line in result.unloaded:
            self.stdout.write(f"  Unloaded {line}")
        if result.stopped_reason:
            # Not an error: the job simply does nothing while the shuttle is unavailable.
            self.stdout.write(self.style.WARNING(f"  Stopped: {result.stopped_reason}"))
