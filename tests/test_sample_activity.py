from __future__ import annotations

import random

from django.core.management import call_command

from warehouse.models import Location, Movement, Pallet, Shuttle, ShuttleStatus
from warehouse.sample_data import MAX_OCCUPANCY, ensure_sample_history, simulate_activity
from warehouse.services import LoadCommand, load_pallet


class AlwaysLoad(random.Random):
    """Picks the highest occupancy target, so every step wants to load."""

    def randint(self, a: int, b: int) -> int:
        return b


def real_pallet(code: str, technician) -> Pallet:
    return load_pallet(
        LoadCommand(
            pallet_number=f"REAL-{code}",
            barcode=f"REAL{code}",
            product_name="Real stock",
            quantity=5,
            location_code=code,
        ),
        actor=technician,
    )


class TestSimulateActivity:
    def test_operations_go_through_the_stock_services(self):
        result = simulate_activity(operations=5, rng=random.Random(1))

        changes = len(result.loaded) + len(result.unloaded)
        assert changes == 5
        # Every change wrote an audit movement, and loaded pallets are flagged as sample data.
        assert Movement.objects.filter(actor__isnull=True).count() == changes
        assert Pallet.objects.filter(is_sample=False).count() == 0

    def test_never_unloads_real_stock(self, technician):
        ensure_sample_history(actor=technician)
        real = real_pallet("E5", technician)

        simulate_activity(operations=10, rng=random.Random(2))

        assert Pallet.objects.get(pk=real.pk).is_in_stock

    def test_numbers_continue_after_the_seeded_history(self, technician):
        ensure_sample_history(actor=technician)
        seeded = Pallet.objects.filter(is_sample=True).count()
        stock_before = Pallet.objects.in_stock().count()

        result = simulate_activity(operations=1, rng=AlwaysLoad(3))

        assert result.loaded[0].startswith(f"PLT-{1001 + seeded:05d} -> ")
        assert Pallet.objects.in_stock().count() == stock_before + 1

    def test_keeps_sample_stock_within_bounds(self):
        simulate_activity(operations=10, rng=random.Random(4))
        assert Pallet.objects.in_stock().filter(is_sample=True).count() <= MAX_OCCUPANCY

    def test_stops_quietly_when_the_shuttle_is_unavailable(self):
        Shuttle.objects.update(status=ShuttleStatus.MAINTENANCE)

        result = simulate_activity(operations=3, rng=random.Random(5))

        assert result.stopped_reason.endswith("is maintenance.")
        assert not Pallet.objects.exists()

    def test_full_warehouse_only_unloads(self, technician):
        for location in Location.objects.free():
            real_pallet(location.code, technician)
        simulate_activity(operations=3, rng=random.Random(6))
        assert not Pallet.objects.filter(is_sample=True).exists()

    def test_command_runs(self, capsys):
        call_command("simulate_activity", "--operations", "2", "--seed", "7")
        assert "Loaded" in capsys.readouterr().out
