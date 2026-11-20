"""Per-product fixes from a lookup file: barcodes the invoice doesn't print, and case splits.

Some suppliers print only their own product code (Coca-Cola's "Material No.", Campbells'
"ITM NO."), but Tower arrives those invoices by barcode. ``lookups/<profile id>_barcodes.csv``
maps the supplier's code to the barcode the shop scans:

    Supplier Code,Barcode,Split Into,Description,Note
    953346,9300675079655,,375 CAN IB24 COCA-COLA ZERO SUGAR,
    168117,9327329016620,10,PARK&SIMPS CLS ORIGINAL 200X20,

``Split Into`` (optional) is for lines the supplier invoices as one unit that Tower stocks as
several: a cigarette carton of 10 packs, a cube of 30 cans. The row's quantity is multiplied
by it, and its unit cost and RRP divided by it.

Extra columns (Description, Note, ...) are for people and are ignored here. A blank barcode
means "not known yet".
"""

from __future__ import annotations

import csv
import dataclasses
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from invoice_extractor.errors import ValidationFailed
from invoice_extractor.tower_csv import TowerRow

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LOOKUP_DIR = PROJECT_DIR / "lookups"
LOOKUP_DIR_VARIABLE = "INVOICE_LOOKUP_DIR"
LOOKUP_FILE_SUFFIX = "_barcodes.csv"
SUPPLIER_CODE_COLUMN = "Supplier Code"
BARCODE_COLUMN = "Barcode"
SPLIT_INTO_COLUMN = "Split Into"
# utf-8-sig also accepts a file saved with a BOM (e.g. by Excel or Notepad).
LOOKUP_ENCODING = "utf-8-sig"


@dataclass(frozen=True)
class LookupEntry:
    """What the lookup knows about one supplier code."""

    barcode: str = ""
    split_into: int | None = None


def lookup_dir() -> Path:
    """The folder holding lookup files: $INVOICE_LOOKUP_DIR, or <project>/lookups."""
    configured = os.environ.get(LOOKUP_DIR_VARIABLE, "").strip()
    if configured:
        return Path(configured)
    return DEFAULT_LOOKUP_DIR


def lookup_path(profile_id: str) -> Path:
    """Where the lookup file for one invoice type lives, e.g. lookups/coke_barcodes.csv."""
    return lookup_dir() / f"{profile_id}{LOOKUP_FILE_SUFFIX}"


def parse_split_into(text: str, supplier_code: str, file_name: str) -> int | None:
    """A whole number of 2 or more, or None when blank (or 1, which changes nothing)."""
    cleaned = text.strip()
    if cleaned == "":
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation as error:
        raise ValidationFailed(
            f"In {file_name}, 'Split Into' for {supplier_code} must be a whole number, "
            f"not '{text}'."
        ) from error
    if value != value.to_integral_value() or value < 1:
        raise ValidationFailed(
            f"In {file_name}, 'Split Into' for {supplier_code} must be a whole number of 1 or "
            f"more, not '{text}'."
        )
    if value == 1:
        return None
    return int(value)


def load_barcode_lookup(path: Path) -> dict[str, LookupEntry]:
    """Read a lookup file into {supplier code: LookupEntry}. A missing file gives {}.

    Raises ValidationFailed if the file lacks the required columns, has a bad 'Split Into',
    or lists one supplier code twice with different values.
    """
    if not path.exists():
        return {}

    lookup: dict[str, LookupEntry] = {}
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
            if not supplier_code:
                continue
            entry = LookupEntry(
                barcode=(record.get(BARCODE_COLUMN) or "").strip(),
                split_into=parse_split_into(
                    record.get(SPLIT_INTO_COLUMN) or "", supplier_code, path.name
                ),
            )
            if entry == LookupEntry():
                continue
            existing = lookup.get(supplier_code)
            if existing is not None and existing != entry:
                raise ValidationFailed(
                    f"The barcode lookup {path.name} lists supplier code {supplier_code} "
                    "twice with different values."
                )
            lookup[supplier_code] = entry
    return lookup


def split_row(row: TowerRow, split_into: int) -> TowerRow:
    """One invoiced unit holds ``split_into`` Tower units: more of them, each cheaper."""
    divisor = Decimal(split_into)
    rrp = row.rrp
    if rrp is not None:
        rrp = rrp / divisor
    return dataclasses.replace(
        row,
        quantity=row.quantity * divisor,
        cost_inc_gst=row.cost_inc_gst / divisor,
        rrp=rrp,
    )


def apply_lookup(rows: list[TowerRow], lookup: dict[str, LookupEntry]) -> list[TowerRow]:
    """Apply splits and fill blank barcodes. A barcode printed on the invoice always wins."""
    updated: list[TowerRow] = []
    for row in rows:
        entry = lookup.get(row.item_code)
        if entry is None:
            updated.append(row)
            continue
        if entry.split_into is not None:
            row = split_row(row, entry.split_into)
        if not row.barcode and entry.barcode:
            # TowerRow is frozen, so build a copy with the barcode set.
            row = dataclasses.replace(row, barcode=entry.barcode)
        updated.append(row)
    return updated
