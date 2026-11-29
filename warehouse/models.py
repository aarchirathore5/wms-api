"""Warehouse domain model.

Invariants are enforced by the database, not only by Python code, so they hold
even under concurrent requests or a buggy future code path:

* a storage location holds at most one in-stock pallet  (partial unique index)
* pallet numbers and barcodes are unique among in-stock pallets
* quantities are positive; ``status`` and ``unloaded_at`` always agree
* shuttle battery is within 0-100 %

Unloaded pallets are kept (status ``unloaded``) rather than deleted. That makes
the pallet table a complete lifecycle record from which historical occupancy is
computed, and lets a pallet number be reused once its pallet has left.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Exists, OuterRef, Prefetch, Q
from django.utils import timezone

from warehouse.layout import COLUMNS, ROWS

MAX_PALLET_QUANTITY: Final = 100_000


# --------------------------------------------------------------------------- #
# Locations
# --------------------------------------------------------------------------- #
class LocationKind(models.TextChoices):
    TRANSFER = "transfer", "Transfer point"
    STORAGE = "storage", "Storage"


class LocationQuerySet(models.QuerySet["Location"]):
    def storage(self) -> LocationQuerySet:
        return self.filter(kind=LocationKind.STORAGE)

    def annotate_occupancy(self) -> LocationQuerySet:
        """Add a boolean ``is_occupied`` computed with a correlated EXISTS subquery."""
        stored_here = Pallet.objects.in_stock().filter(location=OuterRef("pk"))
        return self.annotate(is_occupied=Exists(stored_here))

    def free(self) -> LocationQuerySet:
        return self.storage().annotate_occupancy().filter(is_occupied=False)

    def with_current_pallet(self) -> LocationQuerySet:
        """Prefetch the in-stock pallet (if any) in one extra query for the whole grid."""
        return self.prefetch_related(
            Prefetch("pallets", queryset=Pallet.objects.in_stock(), to_attr="stored_pallets")
        )


class Location(models.Model):
    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=16, choices=LocationKind.choices)

    objects = LocationQuerySet.as_manager()

    class Meta:
        ordering = ["row", "column"]
        constraints = [
            models.UniqueConstraint(fields=["column", "row"], name="location_unique_cell"),
            models.CheckConstraint(
                condition=Q(column__in=COLUMNS) & Q(row__gte=ROWS[0]) & Q(row__lte=ROWS[-1]),
                name="location_within_grid",
            ),
        ]

    def __str__(self) -> str:
        return self.code

    @property
    def is_storage(self) -> bool:
        return self.kind == LocationKind.STORAGE

    @property
    def current_pallet(self) -> Pallet | None:
        """The in-stock pallet here, using the prefetch from ``with_current_pallet`` if present."""
        stored: list[Pallet] | None = getattr(self, "stored_pallets", None)
        if stored is not None:
            return stored[0] if stored else None
        return self.pallets.in_stock().first()


# --------------------------------------------------------------------------- #
# Pallets
# --------------------------------------------------------------------------- #
class PalletStatus(models.TextChoices):
    STORED = "stored", "In storage"
    UNLOADED = "unloaded", "Unloaded"


def stored_at(moment: datetime) -> Q:
    """Q expression: "this pallet was in stock at ``moment``" (events at ``moment`` included).

    Used by the occupancy-history aggregation. Current stock (``in_stock`` below)
    filters on ``status`` instead, which the partial unique indexes also use. The
    two agree because a CHECK constraint ties ``status`` to ``unloaded_at``.
    """
    return Q(loaded_at__lte=moment) & (Q(unloaded_at__isnull=True) | Q(unloaded_at__gt=moment))


class PalletQuerySet(models.QuerySet["Pallet"]):
    def in_stock(self) -> PalletQuerySet:
        return self.filter(status=PalletStatus.STORED)

    def search(self, term: str) -> PalletQuerySet:
        term = term.strip()
        if not term:
            return self
        return self.filter(
            Q(pallet_number__icontains=term)
            | Q(barcode__icontains=term)
            | Q(product_name__icontains=term)
            | Q(location__code__iexact=term)
        )


_IN_STOCK = Q(status=PalletStatus.STORED)


class Pallet(models.Model):
    pallet_number = models.CharField(max_length=32)
    barcode = models.CharField(max_length=64)
    product_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_PALLET_QUANTITY)]
    )
    # For unloaded pallets this is the location they were last stored in.
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="pallets")
    status = models.CharField(
        max_length=16, choices=PalletStatus.choices, default=PalletStatus.STORED
    )
    loaded_at = models.DateTimeField(default=timezone.now)
    unloaded_at = models.DateTimeField(null=True, blank=True)
    #: Marks rows generated by ``seed_demo`` so sample data can be reset in isolation.
    is_sample = models.BooleanField(default=False, editable=False)

    objects = PalletQuerySet.as_manager()

    class Meta:
        ordering = ["-loaded_at", "-id"]
        indexes = [
            models.Index(fields=["status"], name="pallet_status_idx"),
            models.Index(fields=["loaded_at", "unloaded_at"], name="pallet_lifecycle_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["location"],
                condition=_IN_STOCK,
                name="pallet_one_per_location",
                violation_error_message="This storage location is already occupied.",
            ),
            models.UniqueConstraint(
                fields=["pallet_number"],
                condition=_IN_STOCK,
                name="pallet_number_unique_in_stock",
            ),
            models.UniqueConstraint(
                fields=["barcode"], condition=_IN_STOCK, name="pallet_barcode_unique_in_stock"
            ),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="pallet_quantity_positive"),
            models.CheckConstraint(
                condition=(
                    Q(status=PalletStatus.STORED, unloaded_at__isnull=True)
                    | Q(status=PalletStatus.UNLOADED, unloaded_at__isnull=False)
                ),
                name="pallet_status_matches_unloaded_at",
            ),
            models.CheckConstraint(
                condition=Q(unloaded_at__isnull=True) | Q(unloaded_at__gte=models.F("loaded_at")),
                name="pallet_unloaded_after_loaded",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.pallet_number} ({self.get_status_display()})"

    @property
    def is_in_stock(self) -> bool:
        return self.status == PalletStatus.STORED


# --------------------------------------------------------------------------- #
# Shuttle
# --------------------------------------------------------------------------- #
class ShuttleStatus(models.TextChoices):
    IDLE = "idle", "Idle"
    CHARGING = "charging", "Charging"
    MAINTENANCE = "maintenance", "Maintenance"
    OFFLINE = "offline", "Offline"


class Shuttle(models.Model):
    #: Statuses in which the shuttle accepts transfer jobs.
    OPERATIONAL_STATUSES: Final = frozenset({ShuttleStatus.IDLE})
    MIN_OPERATING_BATTERY: Final = 10

    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(
        max_length=16, choices=ShuttleStatus.choices, default=ShuttleStatus.IDLE
    )
    battery_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    last_operation_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier"]
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percent__gte=0) & Q(battery_percent__lte=100),
                name="shuttle_battery_range",
            ),
        ]

    def __str__(self) -> str:
        return self.identifier

    def unavailability_reason(self) -> str | None:
        """Why the shuttle cannot run a transfer right now, or ``None`` if it can."""
        if self.status not in self.OPERATIONAL_STATUSES:
            return f"Shuttle {self.identifier} is {self.get_status_display().lower()}."
        if self.battery_percent < self.MIN_OPERATING_BATTERY:
            return (
                f"Shuttle {self.identifier} battery is {self.battery_percent}% "
                f"(minimum {self.MIN_OPERATING_BATTERY}% to operate)."
            )
        return None


# --------------------------------------------------------------------------- #
# Movements (append-only audit log)
# --------------------------------------------------------------------------- #
class MovementKind(models.TextChoices):
    LOAD = "load", "Load"  # A1 -> storage location
    UNLOAD = "unload", "Unload"  # storage location -> A1 (leaves stock)


class Movement(models.Model):
    kind = models.CharField(max_length=16, choices=MovementKind.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="movements")
    shuttle = models.ForeignKey(Shuttle, on_delete=models.PROTECT, related_name="movements")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="movements",
    )
    occurred_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.pallet_id} @ {self.location_id}"
