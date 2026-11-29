from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from warehouse.models import Location, Pallet, PalletStatus
from warehouse.sample_data import delete_sample_history, ensure_sample_history
from warehouse.selectors import occupancy_history, warehouse_summary

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=IST)


def at(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, second, tzinfo=IST)


def make_pallet(code: str, loaded: datetime, unloaded: datetime | None = None) -> Pallet:
    return Pallet.objects.create(
        pallet_number=f"H-{code}-{loaded:%d%H%M}",
        barcode=f"BC-{code}-{loaded:%d%H%M}",
        product_name="History item",
        quantity=1,
        location=Location.objects.get(code=code),
        status=PalletStatus.STORED if unloaded is None else PalletStatus.UNLOADED,
        loaded_at=loaded,
        unloaded_at=unloaded,
    )


class TestOccupancyHistory:
    def test_end_of_day_snapshots(self):
        make_pallet("B1", at(15, 8), at(15, 17))  # in and out the same day: never counted
        make_pallet("B2", at(17, 10), at(19, 9))  # counted 17th and 18th only
        make_pallet("B3", at(19, 23, 59, 59))  # just before midnight: counts on the 19th
        make_pallet("B4", at(20, 11))  # today, before "now"
        make_pallet("B5", at(20, 13))  # after "now": not yet in stock

        history = occupancy_history(days=7, now=NOW)

        assert [str(point.date) for point in history] == [f"2026-11-{day}" for day in range(14, 21)]
        assert [point.occupied for point in history] == [0, 0, 0, 1, 1, 1, 2]
        assert all(point.free == 24 - point.occupied for point in history)
        assert history[-1].is_today and history[-1].as_of == NOW
        assert not any(point.is_today for point in history[:-1])

    def test_today_matches_live_state(self, technician):
        ensure_sample_history(actor=technician)
        live = Pallet.objects.in_stock().count()
        assert occupancy_history(days=7)[-1].occupied == live
        assert warehouse_summary().occupied == live

    @pytest.mark.parametrize("days", [1, 7, 31])
    def test_query_count_does_not_grow_with_days(self, days, django_assert_num_queries):
        make_pallet("B1", at(17, 10))
        # One aggregate for every day, plus one count of storage locations (the capacity).
        with django_assert_num_queries(2):
            occupancy_history(days=days, now=NOW)

    @pytest.mark.parametrize("days", [0, 32])
    def test_days_are_bounded(self, days):
        with pytest.raises(ValueError):
            occupancy_history(days=days)

    def test_endpoint_validates_days(self, auditor, client_for):
        response = client_for(auditor).get("/api/v1/dashboard/occupancy-history/?days=90")
        assert response.status_code == 400
        assert "days" in response.json()["error"]["fields"]

    def test_endpoint_defaults_to_seven_days(self, auditor, client_for):
        body = client_for(auditor).get("/api/v1/dashboard/occupancy-history/").json()
        assert len(body) == 7
        assert body[-1]["is_today"] is True


class TestSampleHistory:
    def test_is_reproducible_for_a_given_seed(self, technician):
        def snapshot() -> list[tuple]:
            return list(
                Pallet.objects.filter(is_sample=True)
                .order_by("pallet_number")
                .values_list("pallet_number", "location__code", "loaded_at", "unloaded_at")
            )

        ensure_sample_history(actor=technician, seed=7, now=NOW)
        first = snapshot()
        delete_sample_history()
        ensure_sample_history(actor=technician, seed=7, now=NOW)

        assert first and snapshot() == first

    def test_runs_only_once(self, technician):
        assert ensure_sample_history(actor=technician).created is True
        count = Pallet.objects.count()
        assert ensure_sample_history(actor=technician).created is False
        assert Pallet.objects.count() == count

    def test_never_uses_locations_holding_real_stock(self, technician):
        real = make_pallet("C3", at(1, 9))
        ensure_sample_history(actor=technician)
        assert not Pallet.objects.filter(is_sample=True, location=real.location).exists()
        assert Pallet.objects.get(pk=real.pk).is_in_stock

    def test_leaves_free_capacity(self, technician):
        ensure_sample_history(actor=technician)
        assert Pallet.objects.in_stock().count() <= 17


def test_summary_endpoint(auditor, client_for, technician):
    ensure_sample_history(actor=technician)
    body = client_for(auditor).get("/api/v1/dashboard/summary/").json()
    assert body["capacity"] == 24
    assert body["occupied"] + body["free"] == 24
    assert body["total_units"] == sum(Pallet.objects.in_stock().values_list("quantity", flat=True))
    assert len(body["top_products"]) <= 5
