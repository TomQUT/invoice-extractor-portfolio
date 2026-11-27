"""Refresh tests/fixtures/tower_tax_groups.json from a Tower stock export.

In Tower, export the stock listing for all suppliers as CSV (columns include "Description",
"Barcode" and "GST"), then:

    python tests/make_tower_tax_groups.py path/to/ALL_STOCK.csv

Only the products in the starting barcode list (db/seed_barcodes.sql) are kept: their Tower name
and Tax Group ("GST" or "GST Free"). The tests compare those with the GST each supplier charges.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from sqlalchemy import select  # noqa: E402

from web.database import SEED_FILE, barcodes, make_engine, prepare_database  # noqa: E402

OUTPUT = PROJECT_DIR / "tests" / "fixtures" / "tower_tax_groups.json"
TAX_GROUPS = {"GST": "GST", "FREE": "GST Free"}


def seed_barcodes() -> set[str]:
    engine = make_engine("sqlite://")
    prepare_database(engine, SEED_FILE)
    with engine.connect() as connection:
        return {row.barcode for row in connection.execute(select(barcodes.c.barcode))}


def main(export: Path) -> None:
    wanted = seed_barcodes()
    found: dict[str, dict[str, str]] = {}
    with export.open(encoding="utf-8-sig", errors="replace", newline="") as stream:
        for record in csv.DictReader(stream):
            barcode = (record.get("Barcode") or "").strip()
            if barcode in wanted and barcode not in found:
                found[barcode] = {
                    "tower_name": " ".join((record.get("Description") or "").split()),
                    "tax_group": TAX_GROUPS.get((record.get("GST") or "").strip().upper(), "?"),
                }
    OUTPUT.write_text(json.dumps(dict(sorted(found.items())), indent=2) + "\n", encoding="utf-8")
    missing = sorted(wanted - set(found))
    print(f"{len(found)} products written to {OUTPUT.name}; not in Tower: {missing or 'none'}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
