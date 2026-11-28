from __future__ import annotations

from typing import Any

from rest_framework import serializers

from warehouse.layout import TRANSFER_POINT_CODE
from warehouse.models import (
    MAX_PALLET_QUANTITY,
    Location,
    Movement,
    Pallet,
    PalletStatus,
    Shuttle,
)
from warehouse.selectors import MAX_HISTORY_DAYS
from warehouse.services import LoadCommand

# --------------------------------------------------------------------------- #
# Output (read) serializers
# --------------------------------------------------------------------------- #


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.SlugRelatedField(slug_field="code", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Pallet
        fields = [
            "id",
            "pallet_number",
            "barcode",
            "product_name",
            "quantity",
            "status",
            "status_label",
            "location",
            "loaded_at",
            "unloaded_at",
        ]
        read_only_fields = fields


class PalletMovementSerializer(serializers.ModelSerializer):
    """A movement as seen from its pallet (no need to repeat the pallet fields)."""

    location = serializers.SlugRelatedField(slug_field="code", read_only=True)
    shuttle = serializers.SlugRelatedField(slug_field="identifier", read_only=True)
    actor = serializers.SerializerMethodField()
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = Movement
        fields = ["id", "kind", "kind_label", "location", "shuttle", "actor", "occurred_at"]
        read_only_fields = fields

    def get_actor(self, movement: Movement) -> str | None:
        return movement.actor.username if movement.actor else None


class MovementSerializer(PalletMovementSerializer):
    """An audit-log entry, including enough pallet context to read it standalone."""

    pallet_id = serializers.IntegerField(read_only=True)
    pallet_number = serializers.CharField(source="pallet.pallet_number", read_only=True)
    product_name = serializers.CharField(source="pallet.product_name", read_only=True)

    class Meta(PalletMovementSerializer.Meta):
        fields = [
            *PalletMovementSerializer.Meta.fields,
            "pallet_id",
            "pallet_number",
            "product_name",
        ]
        read_only_fields = fields


class PalletDetailSerializer(PalletSerializer):
    movements = PalletMovementSerializer(many=True, read_only=True)

    class Meta(PalletSerializer.Meta):
        fields = [*PalletSerializer.Meta.fields, "movements"]
        read_only_fields = fields


class LocationSerializer(serializers.ModelSerializer):
    is_occupied = serializers.SerializerMethodField()
    pallet = PalletSerializer(source="current_pallet", read_only=True, allow_null=True)

    class Meta:
        model = Location
        fields = ["code", "column", "row", "kind", "is_occupied", "pallet"]
        read_only_fields = fields

    def get_is_occupied(self, location: Location) -> bool:
        return location.current_pallet is not None


class ShuttleSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    is_available = serializers.SerializerMethodField()
    unavailability_reason = serializers.SerializerMethodField()

    class Meta:
        model = Shuttle
        fields = [
            "identifier",
            "status",
            "status_label",
            "battery_percent",
            "is_available",
            "unavailability_reason",
            "last_operation_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_is_available(self, shuttle: Shuttle) -> bool:
        return shuttle.unavailability_reason() is None

    def get_unavailability_reason(self, shuttle: Shuttle) -> str | None:
        return shuttle.unavailability_reason()


# Dashboard serializers render the frozen dataclasses returned by selectors.
class DailyOccupancySerializer(serializers.Serializer):
    date = serializers.DateField()
    occupied = serializers.IntegerField()
    free = serializers.IntegerField()
    capacity = serializers.IntegerField()
    as_of = serializers.DateTimeField()
    is_today = serializers.BooleanField()


class ProductStockSerializer(serializers.Serializer):
    product_name = serializers.CharField()
    pallets = serializers.IntegerField()
    units = serializers.IntegerField()


class WarehouseSummarySerializer(serializers.Serializer):
    capacity = serializers.IntegerField()
    occupied = serializers.IntegerField()
    free = serializers.IntegerField()
    utilisation_percent = serializers.FloatField()
    total_units = serializers.IntegerField()
    distinct_products = serializers.IntegerField()
    loads_today = serializers.IntegerField()
    unloads_today = serializers.IntegerField()
    oldest_pallet = PalletSerializer(allow_null=True)
    top_products = ProductStockSerializer(many=True)
    as_of = serializers.DateTimeField()


# --------------------------------------------------------------------------- #
# Input (write / query) serializers
# --------------------------------------------------------------------------- #


class LoadPalletSerializer(serializers.Serializer):
    """Validates *shape*; the service validates against warehouse *state*."""

    pallet_number = serializers.RegexField(
        r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$",
        error_messages={
            "invalid": "Use 1-32 letters, digits or hyphens, starting with a letter or digit."
        },
    )
    barcode = serializers.RegexField(
        r"^[A-Za-z0-9-]{4,64}$",
        error_messages={"invalid": "Use 4-64 letters, digits or hyphens."},
    )
    product_name = serializers.CharField(max_length=120)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_PALLET_QUANTITY)
    location = serializers.RegexField(
        r"^[A-Ea-e][1-5]$",
        error_messages={"invalid": "Use a grid location from A1 to E5, e.g. B3."},
    )

    # Identifiers are case-insensitive for humans and scanners: store them upper-cased
    # so "plt-1" and "PLT-1" are recognised as the same pallet.
    def validate_pallet_number(self, value: str) -> str:
        return value.upper()

    def validate_barcode(self, value: str) -> str:
        return value.upper()

    def validate_product_name(self, value: str) -> str:
        return " ".join(value.split())  # collapse runs of whitespace

    def validate_location(self, value: str) -> str:
        code = value.upper()
        if code == TRANSFER_POINT_CODE:
            raise serializers.ValidationError(
                "A1 is the transfer point. Choose a storage location (any cell except A1)."
            )
        return code

    def to_command(self) -> LoadCommand:
        data: dict[str, Any] = self.validated_data
        return LoadCommand(
            pallet_number=data["pallet_number"],
            barcode=data["barcode"],
            product_name=data["product_name"],
            quantity=data["quantity"],
            location_code=data["location"],
        )


class PalletFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=PalletStatus.choices, required=False)
    search = serializers.CharField(required=False, allow_blank=True, max_length=64)
    location = serializers.RegexField(r"^[A-Ea-e][1-5]$", required=False)


class OccupancyHistoryQuerySerializer(serializers.Serializer):
    days = serializers.IntegerField(min_value=1, max_value=MAX_HISTORY_DAYS, default=7)
