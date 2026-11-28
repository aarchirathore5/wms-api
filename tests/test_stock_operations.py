from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from warehouse import services
from warehouse.exceptions import ConcurrentModification
from warehouse.models import (
    Location,
    Movement,
    MovementKind,
    Pallet,
    PalletStatus,
    Shuttle,
    ShuttleStatus,
)

PALLETS = "/api/v1/pallets/"


def error_of(response) -> dict:
    return response.json()["error"]


class TestLoad:
    def test_load_stores_pallet_and_records_movement(self, technician, client_for, load_payload):
        response = client_for(technician).post(PALLETS, load_payload(location="c3"))

        assert response.status_code == 201
        body = response.json()
        assert body["location"] == "C3"
        assert body["status"] == "stored"
        pallet = Pallet.objects.get(pk=body["id"])
        movement = Movement.objects.get(pallet=pallet)
        assert (movement.kind, movement.location.code, movement.actor) == (
            MovementKind.LOAD,
            "C3",
            technician,
        )
        assert Shuttle.objects.get().last_operation_at == movement.occurred_at

    def test_identifiers_are_normalised(self, technician, client_for, load_payload):
        body = (
            client_for(technician)
            .post(
                PALLETS,
                load_payload(
                    pallet_number="plt-9", barcode="ab-12", product_name="  Blue   widgets "
                ),
            )
            .json()
        )
        assert (body["pallet_number"], body["barcode"], body["product_name"]) == (
            "PLT-9",
            "AB-12",
            "Blue widgets",
        )

    def test_map_reflects_load(self, technician, client_for, load_payload):
        client = client_for(technician)
        client.post(PALLETS, load_payload(location="D4"))
        cell = client.get("/api/v1/locations/D4/").json()
        assert cell["is_occupied"] is True
        assert cell["pallet"]["pallet_number"] == "PLT-T1"

    def test_occupied_location_is_rejected(self, technician, client_for, load_payload):
        client = client_for(technician)
        client.post(PALLETS, load_payload())
        response = client.post(PALLETS, load_payload(pallet_number="PLT-T2", barcode="BC-0002"))

        assert response.status_code == 409
        assert error_of(response)["code"] == "location_occupied"
        assert "location" in error_of(response)["fields"]
        assert Pallet.objects.in_stock().count() == 1

    def test_transfer_point_is_not_storage(self, technician, client_for, load_payload):
        response = client_for(technician).post(PALLETS, load_payload(location="A1"))
        assert response.status_code == 400
        assert "transfer point" in error_of(response)["fields"]["location"][0]

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("quantity", 0),
            ("quantity", -5),
            ("quantity", 100_001),
            ("quantity", "ten"),
            ("pallet_number", ""),
            ("pallet_number", "has space"),
            ("barcode", "abc"),
            ("product_name", "   "),
            ("location", "F1"),
            ("location", "B6"),
        ],
    )
    def test_invalid_input_is_rejected_per_field(
        self, technician, client_for, load_payload, field, value
    ):
        response = client_for(technician).post(PALLETS, load_payload(**{field: value}))
        assert response.status_code == 400
        assert field in error_of(response)["fields"]
        assert not Pallet.objects.exists()

    @pytest.mark.parametrize(
        ("field", "code"),
        [("pallet_number", "duplicate_pallet_number"), ("barcode", "duplicate_barcode")],
    )
    def test_identifiers_unique_while_in_stock(
        self, technician, client_for, load_payload, field, code
    ):
        client = client_for(technician)
        first = load_payload()
        client.post(PALLETS, first)
        second = load_payload(pallet_number="PLT-OTHER", barcode="BC-OTHER", location="E5")
        second[field] = str(first[field]).lower()  # case-insensitive match

        response = client.post(PALLETS, second)
        assert response.status_code == 409
        assert error_of(response)["code"] == code

    def test_pallet_number_reusable_after_unload(self, technician, client_for, load_payload):
        client = client_for(technician)
        pallet_id = client.post(PALLETS, load_payload()).json()["id"]
        client.post(f"{PALLETS}{pallet_id}/unload/")

        response = client.post(PALLETS, load_payload(location="E5"))
        assert response.status_code == 201

    @pytest.mark.parametrize(
        ("status", "battery"), [(ShuttleStatus.MAINTENANCE, 90), (ShuttleStatus.IDLE, 5)]
    )
    def test_unavailable_shuttle_blocks_operations(
        self, technician, client_for, load_payload, status, battery
    ):
        Shuttle.objects.update(status=status, battery_percent=battery)
        response = client_for(technician).post(PALLETS, load_payload())
        assert response.status_code == 409
        assert error_of(response)["code"] == "shuttle_unavailable"
        assert not Pallet.objects.exists()


class TestUnload:
    def test_unload_frees_location_and_keeps_history(self, technician, client_for, load_payload):
        client = client_for(technician)
        pallet_id = client.post(PALLETS, load_payload()).json()["id"]

        response = client.post(f"{PALLETS}{pallet_id}/unload/")

        assert response.status_code == 200
        assert response.json()["status"] == "unloaded"
        assert client.get("/api/v1/locations/B2/").json()["is_occupied"] is False
        kinds = list(Movement.objects.filter(pallet_id=pallet_id).values_list("kind", flat=True))
        assert sorted(kinds) == [MovementKind.LOAD, MovementKind.UNLOAD]

    def test_double_unload_is_a_conflict(self, technician, client_for, load_payload):
        client = client_for(technician)
        pallet_id = client.post(PALLETS, load_payload()).json()["id"]
        client.post(f"{PALLETS}{pallet_id}/unload/")

        response = client.post(f"{PALLETS}{pallet_id}/unload/")
        assert response.status_code == 409
        assert error_of(response)["code"] == "pallet_not_in_stock"
        assert Movement.objects.filter(kind=MovementKind.UNLOAD).count() == 1

    def test_unknown_pallet_is_404(self, technician, client_for):
        response = client_for(technician).post(f"{PALLETS}999999/unload/")
        assert response.status_code == 404
        assert error_of(response)["code"] == "not_found"


class TestDatabaseInvariants:
    """The DB itself refuses invalid stock, even if application checks are bypassed."""

    def _pallet(self, **overrides) -> Pallet:
        fields = {
            "pallet_number": "P-1",
            "barcode": "B-1",
            "product_name": "x",
            "quantity": 1,
            "location": Location.objects.get(code="B2"),
            **overrides,
        }
        return Pallet(**fields)

    def test_one_stored_pallet_per_location(self):
        self._pallet().save()
        with pytest.raises(IntegrityError), transaction.atomic():
            self._pallet(pallet_number="P-2", barcode="B-2").save()

    def test_unloaded_pallets_do_not_occupy(self):
        # Explicit timestamps: relying on the loaded_at default would make it a few
        # microseconds *later* than unloaded_at, which the DB (rightly) rejects.
        loaded = timezone.now() - timedelta(hours=1)
        self._pallet(
            status=PalletStatus.UNLOADED,
            loaded_at=loaded,
            unloaded_at=loaded + timedelta(minutes=5),
        ).save()
        self._pallet().save()  # same location, same identifiers: allowed
        assert Pallet.objects.in_stock().count() == 1

    def test_status_and_unloaded_at_must_agree(self):
        with pytest.raises(IntegrityError), transaction.atomic():
            self._pallet(status=PalletStatus.UNLOADED, unloaded_at=None).save()

    def test_lost_race_is_reported_as_conflict(self, technician, monkeypatch):
        """Simulate a concurrent request winning between our check and our insert."""
        self._pallet().save()
        monkeypatch.setattr(Pallet.objects, "in_stock", lambda: Pallet.objects.none())
        command = services.LoadCommand(
            pallet_number="P-2", barcode="B-2", product_name="x", quantity=1, location_code="B2"
        )
        with pytest.raises(ConcurrentModification):
            services.load_pallet(command, actor=technician)
        assert Movement.objects.count() == 0  # nothing partially written
