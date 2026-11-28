"""Business-rule violations for stock operations (translated to HTTP by core.exceptions)."""

from rest_framework import status

from core.exceptions import DomainError


class LocationOccupied(DomainError):
    code = "location_occupied"
    default_message = "The selected storage location is already occupied."
    field = "location"


class NotAStorageLocation(DomainError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "not_a_storage_location"
    default_message = "A1 is the transfer point and cannot store pallets."
    field = "location"


class DuplicatePalletNumber(DomainError):
    code = "duplicate_pallet_number"
    default_message = "A pallet with this number is already in stock."
    field = "pallet_number"


class DuplicateBarcode(DomainError):
    code = "duplicate_barcode"
    default_message = "A pallet with this barcode is already in stock."
    field = "barcode"


class PalletNotInStock(DomainError):
    code = "pallet_not_in_stock"
    default_message = "This pallet is no longer in stock. Refresh the map and try again."


class ShuttleUnavailable(DomainError):
    code = "shuttle_unavailable"
    default_message = "The shuttle is unavailable."


class NoShuttleConfigured(DomainError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "no_shuttle"
    default_message = "No shuttle is configured for this warehouse."


class ConcurrentModification(DomainError):
    code = "concurrent_modification"
    default_message = "The warehouse changed while your request was processed. Refresh and retry."
