"""Write-side use cases: load and unload.

Each operation is one database transaction that

1. locks the shuttle row (one physical shuttle => one transfer at a time),
2. re-checks the business rules against the *current* state,
3. writes the pallet change and an audit ``Movement`` together.

The pre-checks produce precise, user-friendly errors. The database constraints
in ``models.py`` are the final safety net: if a concurrent request slips past
the checks, the resulting ``IntegrityError`` is translated into a 409 instead
of corrupting stock.

Locks are always taken in the same order (shuttle, then pallet) so two
concurrent operations cannot deadlock each other.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import User
from warehouse.exceptions import (
    ConcurrentModification,
    DuplicateBarcode,
    DuplicatePalletNumber,
    LocationOccupied,
    NoShuttleConfigured,
    NotAStorageLocation,
    PalletNotInStock,
    ShuttleUnavailable,
)
from warehouse.models import Location, Movement, MovementKind, Pallet, PalletStatus, Shuttle

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class LoadCommand:
    """Validated, normalised input for :func:`load_pallet`."""

    pallet_number: str
    barcode: str
    product_name: str
    quantity: int
    location_code: str


def _acquire_shuttle() -> Shuttle:
    """Lock and return the warehouse shuttle, or raise if it cannot operate.

    ``SELECT ... FOR UPDATE`` serialises stock operations on PostgreSQL. SQLite
    ignores row locks, but there every write transaction is serialised anyway
    (``transaction_mode=IMMEDIATE`` in settings).
    """
    shuttle = Shuttle.objects.select_for_update().order_by("identifier").first()
    if shuttle is None:
        raise NoShuttleConfigured()
    if reason := shuttle.unavailability_reason():
        raise ShuttleUnavailable(reason)
    return shuttle


def _record_movement(
    *, kind: MovementKind, pallet: Pallet, shuttle: Shuttle, actor: User | None, at: datetime
) -> Movement:
    shuttle.last_operation_at = at
    shuttle.save(update_fields=["last_operation_at", "updated_at"])
    return Movement.objects.create(
        kind=kind,
        pallet=pallet,
        location=pallet.location,
        shuttle=shuttle,
        actor=actor,
        occurred_at=at,
    )


@transaction.atomic
def load_pallet(command: LoadCommand, *, actor: User | None, at: datetime | None = None) -> Pallet:
    """Palletise at A1 and transfer the pallet to ``command.location_code``."""
    at = at or timezone.now()
    shuttle = _acquire_shuttle()

    location = Location.objects.filter(code=command.location_code).first()
    if location is None or not location.is_storage:
        raise NotAStorageLocation(f"{command.location_code} is not a storage location.")

    in_stock = Pallet.objects.in_stock().select_related("location")
    if occupant := in_stock.filter(location=location).first():
        raise LocationOccupied(
            f"Location {location.code} already holds pallet {occupant.pallet_number}."
        )
    if existing := in_stock.filter(pallet_number=command.pallet_number).first():
        raise DuplicatePalletNumber(
            f"Pallet {command.pallet_number} is already in stock at {existing.location.code}."
        )
    if existing := in_stock.filter(barcode=command.barcode).first():
        raise DuplicateBarcode(
            f"Barcode {command.barcode} belongs to pallet {existing.pallet_number} "
            f"at {existing.location.code}."
        )

    try:
        # Savepoint: an IntegrityError must not poison the outer transaction.
        with transaction.atomic():
            pallet = Pallet.objects.create(
                pallet_number=command.pallet_number,
                barcode=command.barcode,
                product_name=command.product_name,
                quantity=command.quantity,
                location=location,
                loaded_at=at,
            )
    except IntegrityError as exc:
        raise ConcurrentModification() from exc

    _record_movement(kind=MovementKind.LOAD, pallet=pallet, shuttle=shuttle, actor=actor, at=at)
    logger.info("Loaded pallet %s into %s", pallet.pallet_number, location.code)
    return pallet


@transaction.atomic
def unload_pallet(pallet_id: int, *, actor: User | None, at: datetime | None = None) -> Pallet:
    """Transfer the pallet back to A1; it leaves warehouse stock immediately."""
    at = at or timezone.now()
    shuttle = _acquire_shuttle()

    pallet = (
        Pallet.objects.select_for_update(of=("self",))
        .select_related("location")
        .filter(pk=pallet_id)
        .first()
    )
    if pallet is None or not pallet.is_in_stock:
        raise PalletNotInStock()

    pallet.status = PalletStatus.UNLOADED
    pallet.unloaded_at = max(at, pallet.loaded_at)
    pallet.save(update_fields=["status", "unloaded_at"])

    _record_movement(kind=MovementKind.UNLOAD, pallet=pallet, shuttle=shuttle, actor=actor, at=at)
    logger.info("Unloaded pallet %s from %s", pallet.pallet_number, pallet.location.code)
    return pallet
