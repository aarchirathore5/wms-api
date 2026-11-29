from django.contrib import admin
from django.http import HttpRequest

from warehouse.models import Location, Movement, Pallet, Shuttle


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("code", "kind", "column", "row")
    list_filter = ("kind",)

    # The grid is fixed reference data created by a migration.
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(Pallet)
class PalletAdmin(admin.ModelAdmin):
    list_display = ("pallet_number", "product_name", "quantity", "location", "status", "loaded_at")
    list_filter = ("status", "is_sample")
    search_fields = ("pallet_number", "barcode", "product_name")
    list_select_related = ("location",)
    # Stock must change through the load/unload services so the audit log stays complete.
    readonly_fields = [field.name for field in Pallet._meta.fields]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    # Pallets leave stock by being unloaded. Every pallet has movements, which protect it
    # from deletion anyway, so a delete button would only ever end in an error.
    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(Movement)
class MovementAdmin(admin.ModelAdmin):
    list_display = ("occurred_at", "kind", "pallet", "location", "actor", "shuttle")
    list_filter = ("kind",)
    list_select_related = ("pallet", "location", "actor", "shuttle")

    # Append-only audit log.
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(Shuttle)
class ShuttleAdmin(admin.ModelAdmin):
    """The only place to change shuttle status/battery (not required by the brief)."""

    list_display = ("identifier", "status", "battery_percent", "last_operation_at", "updated_at")
