"""Per-product fixes from a barcode lookup: barcodes the invoice doesn't print, and case splits.

Some suppliers print only their own product code (Coca-Cola's "Material No.", Campbells'
"ITM NO."), but Tower arrives those invoices by barcode. A lookup maps the supplier's code to
the barcode the shop scans. The web app keeps the lookup in its SQLite database (see
web/barcode_store.py) and edits it on its Barcodes page. ``lookups/<profile id>_barcodes.csv``
is the starting list that is copied into the database the first time the app runs:

    Supplier Code,Barcode,Split Into,Description,Tower Item,Note
    953346,9300675079655,,375 CAN IB24 COCA-COLA ZERO SUGAR,,
    168117,9327329016620,10,PARK&SIMPS CLS ORIGINAL 200X20,,

``Split Into`` (optional) is for lines the supplier invoices as one unit that Tower stocks as
several: a cigarette carton of 10 packs, a cube of 30 cans. The row's quantity is multiplied
by it, and its unit cost and RRP divided by it.

Description, Tower Item and Note are for people. A blank barcode means "not known yet".

Supplier codes are matched ignoring leading zeros, because Excel drops them (001331 -> 1331).
"""

from __future__ import annotations

import csv
import dataclasses
import os
import re
from collections.abc import Mapping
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
DESCRIPTION_COLUMN = "Description"
TOWER_ITEM_COLUMN = "Tower Item"
NOTE_COLUMN = "Note"
# utf-8-sig also accepts a file saved with a BOM (e.g. by Excel or Notepad).
LOOKUP_ENCODING = "utf-8-sig"
# What Excel turns a long barcode into when it saves a CSV: 9.30068E+12, 9300675079655.0
EXCEL_NUMBER_PATTERN = re.compile(r"^\d+(\.\d+)?[eE][+-]?\d+$|^\d+\.0+$")


@dataclass(frozen=True)
class LookupEntry:
    """What the lookup knows about one supplier code."""

    barcode: str = ""
    split_into: int | None = None


@dataclass(frozen=True)
class LookupRow:
    """One line of a lookup file, with the columns people read as well."""

    supplier_code: str
    barcode: str = ""
    split_into: int | None = None
    description: str = ""
    tower_item: str = ""
    note: str = ""

    @property
    def entry(self) -> LookupEntry:
        return LookupEntry(self.barcode, self.split_into)


def lookup_dir() -> Path:
    """The folder holding lookup files: $INVOICE_LOOKUP_DIR, or <project>/lookups."""
    configured = os.environ.get(LOOKUP_DIR_VARIABLE, "").strip()
    if configured:
        return Path(configured)
    return DEFAULT_LOOKUP_DIR


def lookup_path(profile_id: str) -> Path:
    """Where the lookup file for one invoice type lives, e.g. lookups/coke_barcodes.csv."""
    return lookup_dir() / f"{profile_id}{LOOKUP_FILE_SUFFIX}"


def normalize_supplier_code(code: str) -> str:
    """The form codes are compared in: trimmed, upper case, leading zeros ignored."""
    cleaned = code.strip().upper()
    if cleaned.isdigit():
        return cleaned.lstrip("0") or "0"
    return cleaned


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


def check_lookup_barcode(barcode: str, supplier_code: str, file_name: str) -> str:
    """Return the trimmed barcode, or raise if it is not digits (e.g. Excel mangled it)."""
    cleaned = barcode.strip()
    if cleaned == "" or cleaned.isdigit():
        return cleaned
    if EXCEL_NUMBER_PATTERN.match(cleaned):
        raise ValidationFailed(
            f"In {file_name}, the barcode for {supplier_code} is '{cleaned}'. Excel changes long "
            "barcodes like this when it saves a CSV. Type the full barcode again (in Notepad, "
            "not Excel), or use the Barcodes page."
        )
    raise ValidationFailed(
        f"In {file_name}, the barcode for {supplier_code} must be digits only, not '{cleaned}'."
    )


def read_lookup_rows(path: Path, *, keep_blank: bool = False) -> list[LookupRow]:
    """Read every useful line of a lookup file. A missing file gives [].

    Lines with no barcode and no split change nothing and are skipped, unless keep_blank
    (the database keeps them so the Barcodes page can list what still needs scanning).

    Raises ValidationFailed if the file lacks the required columns, has a bad barcode or
    'Split Into', or lists one supplier code twice with different values.
    """
    if not path.exists():
        return []

    rows: dict[str, LookupRow] = {}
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
            row = LookupRow(
                supplier_code=supplier_code,
                barcode=check_lookup_barcode(
                    record.get(BARCODE_COLUMN) or "", supplier_code, path.name
                ),
                split_into=parse_split_into(
                    record.get(SPLIT_INTO_COLUMN) or "", supplier_code, path.name
                ),
                description=(record.get(DESCRIPTION_COLUMN) or "").strip(),
                tower_item=(record.get(TOWER_ITEM_COLUMN) or "").strip(),
                note=(record.get(NOTE_COLUMN) or "").strip(),
            )
            if row.entry == LookupEntry() and not keep_blank:
                continue
            key = normalize_supplier_code(supplier_code)
            existing = rows.get(key)
            if existing is not None and existing.entry != row.entry:
                raise ValidationFailed(
                    f"The barcode lookup {path.name} lists supplier code {supplier_code} "
                    "twice with different values."
                )
            rows[key] = row
    return list(rows.values())


def load_barcode_lookup(path: Path) -> dict[str, LookupEntry]:
    """Read a lookup file into {supplier code: LookupEntry}. A missing file gives {}."""
    return {row.supplier_code: row.entry for row in read_lookup_rows(path)}


def split_row(row: TowerRow, split_into: int) -> TowerRow:
    """One invoiced unit holds ``split_into`` Tower units: more of them, each cheaper."""
    divisor = Decimal(split_into)
    rrp = row.rrp
    if rrp is not None:
        rrp = rrp / divisor
    cost_ex_gst = row.cost_ex_gst
    if cost_ex_gst is not None:
        cost_ex_gst = cost_ex_gst / divisor
    return dataclasses.replace(
        row,
        quantity=row.quantity * divisor,
        cost_inc_gst=row.cost_inc_gst / divisor,
        rrp=rrp,
        cost_ex_gst=cost_ex_gst,
    )


def apply_lookup(rows: list[TowerRow], lookup: Mapping[str, LookupEntry]) -> list[TowerRow]:
    """Apply splits and fill blank barcodes. A barcode printed on the invoice always wins."""
    by_code = {normalize_supplier_code(code): entry for code, entry in lookup.items()}
    updated: list[TowerRow] = []
    for row in rows:
        entry = by_code.get(normalize_supplier_code(row.item_code))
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
