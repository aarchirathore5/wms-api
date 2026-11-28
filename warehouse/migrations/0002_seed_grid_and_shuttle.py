"""Reference data: the 25 grid cells and the warehouse's shuttle.

This is part of the schema's meaning (a warehouse without its floor plan is
not a valid state), so it lives in a migration rather than in ``seed_demo``.
Values are frozen here on purpose: migrations must keep producing the same
result even if ``warehouse.layout`` changes later.
"""

from django.db import migrations

COLUMNS = ("A", "B", "C", "D", "E")
ROWS = (1, 2, 3, 4, 5)
TRANSFER_POINT = "A1"


def create_grid_and_shuttle(apps, schema_editor):
    Location = apps.get_model("warehouse", "Location")
    Shuttle = apps.get_model("warehouse", "Shuttle")
    for row in ROWS:
        for column in COLUMNS:
            code = f"{column}{row}"
            Location.objects.update_or_create(
                code=code,
                defaults={
                    "column": column,
                    "row": row,
                    "kind": "transfer" if code == TRANSFER_POINT else "storage",
                },
            )
    Shuttle.objects.get_or_create(
        identifier="SH-01", defaults={"status": "idle", "battery_percent": 87}
    )


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0001_initial")]

    operations = [
        # Reverse is a no-op: rolling back 0001 drops the tables anyway.
        migrations.RunPython(create_grid_and_shuttle, migrations.RunPython.noop),
    ]
