"""The physical floor plan: a 5x5 grid, columns A-E, rows 1-5, A1 = transfer point."""

from __future__ import annotations

from typing import Final

COLUMNS: Final = ("A", "B", "C", "D", "E")
ROWS: Final = (1, 2, 3, 4, 5)
TRANSFER_POINT_CODE: Final = "A1"

#: Accepts "b2" as well as "B2"; the API normalises to upper case.
LOCATION_CODE_PATTERN: Final = r"[A-Ea-e][1-5]"
