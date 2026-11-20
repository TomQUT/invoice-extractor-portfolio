"""Fill in barcodes that a supplier's invoice does not print, from a local lookup file.

Some suppliers (e.g. Coca-Cola) print only their own product code, but Tower arrives those
suppliers' invoices by barcode. ``lookups/<profile id>_barcodes.csv`` maps the supplier's code
to the barcode the shop scans:

    Supplier Code,Barcode,Description,Note
    953346,9300675079655,375 CAN IB24 COCA-COLA ZERO SUGAR,

Extra columns (Description, Note) are for people and are ignored here. A row with a blank
barcode means "not known yet". The lookup is a store-specific file and is kept out of git.
"""

from __future__ import annotations

import csv
import dataclasses
import os
from pathlib import Path

from invoice_extractor.errors import ValidationFailed
from invoice_extractor.tower_csv import TowerRow

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LOOKUP_DIR = PROJECT_DIR / "lookups"
LOOKUP_DIR_VARIABLE = "INVOICE_LOOKUP_DIR"
LOOKUP_FILE_SUFFIX = "_barcodes.csv"
SUPPLIER_CODE_COLUMN = "Supplier Code"
BARCODE_COLUMN = "Barcode"
# utf-8-sig also accepts a file saved with a BOM (e.g. by Excel or Notepad).
LOOKUP_ENCODING = "utf-8-sig"


def lookup_dir() -> Path:
    """The folder holding lookup files: $INVOICE_LOOKUP_DIR, or <project>/lookups."""
    configured = os.environ.get(LOOKUP_DIR_VARIABLE, "").strip()
    if configured:
        return Path(configured)
    return DEFAULT_LOOKUP_DIR


def lookup_path(profile_id: str) -> Path:
    """Where the lookup file for one invoice type lives, e.g. lookups/coke_barcodes.csv."""
    return lookup_dir() / f"{profile_id}{LOOKUP_FILE_SUFFIX}"


def load_barcode_lookup(path: Path) -> dict[str, str]:
    """Read a lookup file into {supplier code: barcode}. A missing file gives an empty dict.

    Rows with a blank barcode are skipped. Raises ValidationFailed if the file is unreadable,
    lacks the required columns, or lists one supplier code with two different barcodes.
    """
    if not path.exists():
        return {}

    lookup: dict[str, str] = {}
    with path.open(encoding=LOOKUP_ENCODING, newline="") as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames or []
        if SUPPLIER_CODE_COLUMN not in columns or BARCODE_COLUMN not in columns:
            raise ValidationFailed(
                f"The barcode lookup {path.name} needs the columns "
                f"'{SUPPLIER_CODE_COLUMN}' and '{BARCODE_COLUMN}'."
            )
        for record in reader:
            supplier_code = (record.get(SUPPLIER_CODE_COLUMN) or "").strip()
            barcode = (record.get(BARCODE_COLUMN) or "").strip()
            if not supplier_code or not barcode:
                continue
            existing = lookup.get(supplier_code)
            if existing is not None and existing != barcode:
                raise ValidationFailed(
                    f"The barcode lookup {path.name} lists supplier code {supplier_code} "
                    f"twice with different barcodes ({existing} and {barcode})."
                )
            lookup[supplier_code] = barcode
    return lookup


def fill_missing_barcodes(rows: list[TowerRow], lookup: dict[str, str]) -> list[TowerRow]:
    """Return the rows with blank barcodes filled from the lookup. Printed barcodes win."""
    filled: list[TowerRow] = []
    for row in rows:
        barcode = lookup.get(row.item_code, "")
        if row.barcode or not barcode:
            filled.append(row)
            continue
        # TowerRow is frozen, so build a copy with the barcode set.
        filled.append(dataclasses.replace(row, barcode=barcode))
    return filled
