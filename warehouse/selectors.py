"""Read-side queries (the counterpart of ``services.py``).

Selectors return plain data (querysets or frozen dataclasses) and never write.
Each function is shaped around one screen and keeps its query count constant
regardless of how much stock there is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.db.models import Count, Q, QuerySet, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from warehouse.models import Location, Movement, MovementKind, Pallet, stored_at

MAX_HISTORY_DAYS = 31


def warehouse_map() -> QuerySet[Location]:
    """All 25 cells with their in-stock pallet: exactly two queries."""
    return Location.objects.with_current_pallet().order_by("row", "column")


# --------------------------------------------------------------------------- #
# Occupancy history
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class DailyOccupancy:
    date: date
    occupied: int
    free: int
    capacity: int
    #: The instant the snapshot describes: end of day, or "now" for today.
    as_of: datetime
    is_today: bool


def occupancy_history(*, days: int = 7, now: datetime | None = None) -> list[DailyOccupancy]:
    """Occupancy at the end of each of the last ``days`` days (today = live value).

    Definition: for a past day D, ``occupied`` is the number of pallets in stock
    at 23:59:59.999999 on D in the warehouse time zone (settings.TIME_ZONE). For
    today the snapshot is taken at ``now``, so the last point always equals the
    live map. Values are derived from pallet ``loaded_at``/``unloaded_at``
    timestamps, i.e. from the same rows that drive the current state; there is
    no separate snapshot table that could drift.

    All days are computed in ONE query using conditional aggregation::

        SELECT COUNT(id) FILTER (WHERE <in stock at t0>) AS d0,
               COUNT(id) FILTER (WHERE <in stock at t1>) AS d1, ...
    """
    if not 1 <= days <= MAX_HISTORY_DAYS:
        raise ValueError(f"days must be between 1 and {MAX_HISTORY_DAYS}")

    now = now or timezone.now()
    tz = timezone.get_current_timezone()
    today = timezone.localdate(now, tz)
    capacity = Location.objects.storage().count()

    snapshots: list[tuple[date, datetime]] = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        as_of = now if offset == 0 else datetime.combine(day, time.max, tzinfo=tz)
        snapshots.append((day, as_of))

    counts = Pallet.objects.aggregate(
        **{
            f"d{index}": Count("pk", filter=stored_at(as_of))
            for index, (_, as_of) in enumerate(snapshots)
        }
    )
    return [
        DailyOccupancy(
            date=day,
            occupied=counts[f"d{index}"],
            free=capacity - counts[f"d{index}"],
            capacity=capacity,
            as_of=as_of,
            is_today=day == today,
        )
        for index, (day, as_of) in enumerate(snapshots)
    ]


# --------------------------------------------------------------------------- #
# Current summary
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class ProductStock:
    product_name: str
    pallets: int
    units: int


@dataclass(frozen=True, slots=True)
class WarehouseSummary:
    capacity: int
    occupied: int
    free: int
    utilisation_percent: float
    total_units: int
    distinct_products: int
    loads_today: int
    unloads_today: int
    oldest_pallet: Pallet | None
    top_products: list[ProductStock]
    as_of: datetime


def warehouse_summary(*, now: datetime | None = None) -> WarehouseSummary:
    now = now or timezone.now()
    tz = timezone.get_current_timezone()
    start_of_today = datetime.combine(timezone.localdate(now, tz), time.min, tzinfo=tz)

    capacity = Location.objects.storage().count()
    in_stock = Pallet.objects.in_stock()
    stock = in_stock.aggregate(
        occupied=Count("pk"),
        total_units=Coalesce(Sum("quantity"), 0),
        distinct_products=Count("product_name", distinct=True),
    )
    activity = Movement.objects.filter(
        occurred_at__gte=start_of_today, occurred_at__lte=now
    ).aggregate(
        loads=Count("pk", filter=Q(kind=MovementKind.LOAD)),
        unloads=Count("pk", filter=Q(kind=MovementKind.UNLOAD)),
    )
    top_products = [
        ProductStock(**row)
        for row in in_stock.values("product_name")
        .annotate(pallets=Count("pk"), units=Sum("quantity"))
        .order_by("-units", "product_name")[:5]
    ]
    occupied = stock["occupied"]
    return WarehouseSummary(
        capacity=capacity,
        occupied=occupied,
        free=capacity - occupied,
        utilisation_percent=round(100 * occupied / capacity, 1) if capacity else 0.0,
        total_units=stock["total_units"],
        distinct_products=stock["distinct_products"],
        loads_today=activity["loads"],
        unloads_today=activity["unloads"],
        oldest_pallet=in_stock.select_related("location").order_by("loaded_at").first(),
        top_products=top_products,
        as_of=now,
    )
