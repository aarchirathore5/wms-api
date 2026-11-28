"""Reproducible synthetic stock history for the auditor dashboard.

The generator replays a deterministic sequence of loads and unloads over the
past eight days (``random.Random(seed)``: same seed -> same sequence). The rows
it writes are ordinary ``Pallet`` and ``Movement`` records, flagged
``is_sample=True``. Because historical occupancy is *computed* from those
records, the chart's last point always equals the live map: there is no
separate "history" table that could contradict current state.

Timestamps are relative to the moment the seed runs, so the chart always shows
the last seven days whenever the evaluator sets the database up.

Safety properties:

* idempotent: if any sample pallet exists, nothing is generated again;
* non-destructive: only locations that are free at seed time are used, so
  stock created by real users is never displaced;
* bounded: the simulated warehouse never exceeds ``MAX_OCCUPANCY`` pallets,
  leaving free cells for manual testing and the Playwright suite.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Final

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from core.exceptions import DomainError
from warehouse.exceptions import NoShuttleConfigured, ShuttleUnavailable
from warehouse.models import Location, Movement, MovementKind, Pallet, PalletStatus, Shuttle
from warehouse.services import LoadCommand, load_pallet, unload_pallet

DEFAULT_SEED: Final = 20261201
HISTORY_DAYS: Final = 8  # one extra day so the first chart day starts with stock
MIN_OCCUPANCY: Final = 6
MAX_OCCUPANCY: Final = 17
QUANTITIES: Final = (12, 24, 36, 48, 60, 80, 96, 120, 200, 240)

PRODUCTS: Final = (
    "Ball Bearings 6204-2RS",
    "Copper Wire Spool 2.5mm",
    "Hydraulic Hose 1/2in",
    "Steel Fasteners M8",
    "LED Panel 600x600",
    "PVC Conduit 25mm",
    "Industrial Gloves (L)",
    "Packing Tape 48mm",
    "Air Filter F7",
    "Cable Ties 300mm",
    "Safety Helmets",
    "Lubricant ISO VG 68",
)


def gs1_check_digit(digits: str) -> str:
    """GS1 mod-10 check digit (used by SSCC-18 pallet labels and EAN-13)."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits)))
    return str((10 - total % 10) % 10)


def make_sscc(serial: int) -> str:
    """An 18-digit SSCC: extension digit + fictitious company prefix + serial + check digit."""
    body = f"0890123{serial:010d}"
    return body + gs1_check_digit(body)


@dataclass(slots=True)
class _DraftPallet:
    number: int
    location: Location
    product: str
    quantity: int
    loaded_at: datetime
    unloaded_at: datetime | None = None


@dataclass(slots=True)
class SampleHistoryResult:
    created: bool
    pallets: int = 0
    movements: int = 0
    in_stock: int = 0
    reason: str = ""


@dataclass(slots=True)
class _Simulation:
    rng: random.Random
    free: list[Location]
    stored: list[_DraftPallet] = field(default_factory=list)
    finished: list[_DraftPallet] = field(default_factory=list)
    next_number: int = 1001

    def load(self, at: datetime) -> None:
        location = self.free.pop(self.rng.randrange(len(self.free)))
        self.stored.append(
            _DraftPallet(
                number=self.next_number,
                location=location,
                product=self.rng.choice(PRODUCTS),
                quantity=self.rng.choice(QUANTITIES),
                loaded_at=at,
            )
        )
        self.next_number += 1

    def unload(self, at: datetime) -> None:
        pallet = self.stored.pop(self.rng.randrange(len(self.stored)))
        pallet.unloaded_at = at
        self.finished.append(pallet)
        self.free.append(pallet.location)

    @property
    def occupancy(self) -> int:
        return len(self.stored)


def _working_day_times(rng: random.Random, day_start: datetime, count: int) -> list[datetime]:
    """``count`` sorted random instants between 07:00 and 19:00 of the given day."""
    minutes = sorted(rng.sample(range(7 * 60, 19 * 60), count))
    return [day_start + timedelta(minutes=m, seconds=rng.randrange(60)) for m in minutes]


def _simulate(rng: random.Random, free: list[Location], now: datetime) -> _Simulation:
    tz = timezone.get_current_timezone()
    today = timezone.localdate(now, tz)
    sim = _Simulation(rng=rng, free=free)
    capacity = min(MAX_OCCUPANCY, len(free))

    for offset in range(HISTORY_DAYS, -1, -1):
        day_start = datetime.combine(today - timedelta(days=offset), time.min, tzinfo=tz)
        target = rng.randint(min(MIN_OCCUPANCY, capacity), capacity)
        for at in _working_day_times(rng, day_start, rng.randint(3, 7)):
            if at >= now - timedelta(minutes=5):
                break  # never invent events in the future
            should_load = sim.occupancy < target or (sim.occupancy == target and rng.random() < 0.5)
            if should_load and sim.free and sim.occupancy < capacity:
                sim.load(at)
            elif sim.stored:
                sim.unload(at)
    return sim


@transaction.atomic
def ensure_sample_history(
    *, actor: User | None, seed: int = DEFAULT_SEED, now: datetime | None = None
) -> SampleHistoryResult:
    if Pallet.objects.filter(is_sample=True).exists():
        return SampleHistoryResult(created=False, reason="sample history already present")
    shuttle = Shuttle.objects.order_by("identifier").first()
    if shuttle is None:
        return SampleHistoryResult(created=False, reason="no shuttle configured")

    now = now or timezone.now()
    free = list(Location.objects.free().order_by("row", "column"))
    sim = _simulate(random.Random(seed), free, now)

    drafts = sorted([*sim.finished, *sim.stored], key=lambda d: d.number)
    pallets = Pallet.objects.bulk_create(
        Pallet(
            pallet_number=f"PLT-{draft.number:05d}",
            barcode=make_sscc(draft.number),
            product_name=draft.product,
            quantity=draft.quantity,
            location=draft.location,
            status=PalletStatus.STORED if draft.unloaded_at is None else PalletStatus.UNLOADED,
            loaded_at=draft.loaded_at,
            unloaded_at=draft.unloaded_at,
            is_sample=True,
        )
        for draft in drafts
    )

    movements: list[Movement] = []
    for draft, pallet in zip(drafts, pallets, strict=True):
        common = {"pallet": pallet, "location": draft.location, "shuttle": shuttle, "actor": actor}
        movements.append(Movement(kind=MovementKind.LOAD, occurred_at=draft.loaded_at, **common))
        if draft.unloaded_at is not None:
            movements.append(
                Movement(kind=MovementKind.UNLOAD, occurred_at=draft.unloaded_at, **common)
            )
    Movement.objects.bulk_create(movements)

    last_event = max((m.occurred_at for m in movements), default=None)
    if last_event and (shuttle.last_operation_at is None or shuttle.last_operation_at < last_event):
        shuttle.last_operation_at = last_event
        shuttle.save(update_fields=["last_operation_at", "updated_at"])

    return SampleHistoryResult(
        created=True, pallets=len(pallets), movements=len(movements), in_stock=sim.occupancy
    )


@dataclass(slots=True)
class ActivityResult:
    loaded: list[str] = field(default_factory=list)
    unloaded: list[str] = field(default_factory=list)
    stopped_reason: str = ""


def simulate_activity(*, operations: int, rng: random.Random) -> ActivityResult:
    """Perform a few sample loads/unloads *now*, through the normal stock services.

    The seeded history is a fixed 8-day window, so on a long-running hosted demo
    it scrolls out of the 7-day chart. A scheduled job calls this a few times a
    day to keep the chart showing real day-to-day changes.

    Because it uses ``load_pallet`` / ``unload_pallet``, every normal rule
    applies (shuttle lock, free location, unique identifiers, audit movement).
    It only ever unloads sample pallets, so stock loaded by real users is never
    touched. Movements have no actor and show up as "system" in the UI.
    """
    result = ActivityResult()
    for _ in range(operations):
        sample_stock = list(
            Pallet.objects.in_stock().filter(is_sample=True).values_list("pk", flat=True)
        )
        free_codes = list(Location.objects.free().values_list("code", flat=True))
        # A fresh random target each step keeps occupancy wandering between the bounds.
        should_load = len(sample_stock) < rng.randint(MIN_OCCUPANCY, MAX_OCCUPANCY)
        try:
            if should_load and free_codes:
                number = 1001 + Pallet.objects.filter(is_sample=True).count()
                with transaction.atomic():
                    pallet = load_pallet(
                        LoadCommand(
                            pallet_number=f"PLT-{number:05d}",
                            barcode=make_sscc(number),
                            product_name=rng.choice(PRODUCTS),
                            quantity=rng.choice(QUANTITIES),
                            location_code=rng.choice(free_codes),
                        ),
                        actor=None,
                    )
                    Pallet.objects.filter(pk=pallet.pk).update(is_sample=True)
                result.loaded.append(f"{pallet.pallet_number} -> {pallet.location.code}")
            elif sample_stock:
                pallet = unload_pallet(rng.choice(sample_stock), actor=None)
                result.unloaded.append(f"{pallet.pallet_number} <- {pallet.location.code}")
        except (ShuttleUnavailable, NoShuttleConfigured) as exc:
            result.stopped_reason = exc.message
            break
        except DomainError:
            continue  # e.g. a real pallet happens to use the same number: skip this step
    return result


@transaction.atomic
def delete_sample_history() -> tuple[int, int]:
    """Remove only rows created by the generator. Returns (pallets, movements) deleted."""
    movements, _ = Movement.objects.filter(pallet__is_sample=True).delete()
    pallets, _ = Pallet.objects.filter(is_sample=True).delete()
    return pallets, movements
