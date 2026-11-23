"""SQLite store for the barcode lookups: supplier code -> the barcode Tower knows the item by.

Kept in the same SQLite file as the CSV history (data/invoices.db), so one folder holds
everything worth backing up. The Barcodes page and the "add barcode" boxes on blocked invoice
cards edit it. The first time the app runs for a supplier, its lookups/<id>_barcodes.csv is
copied in; after that the database is the list that counts, and the CSV is not read again.

Supplier codes are keyed ignoring leading zeros, so 1331 and 001331 are the same product.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from invoice_extractor.barcode_lookup import (
    LookupEntry,
    normalize_supplier_code,
    read_lookup_rows,
)
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.validation import gtin_check_digit

SCHEMA = """
CREATE TABLE IF NOT EXISTS barcodes (
    supplier      TEXT NOT NULL,
    code_key      TEXT NOT NULL,
    supplier_code TEXT NOT NULL,
    barcode       TEXT NOT NULL DEFAULT '',
    split_into    INTEGER,
    description   TEXT NOT NULL DEFAULT '',
    tower_item    TEXT NOT NULL DEFAULT '',
    note          TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (supplier, code_key)
);
CREATE TABLE IF NOT EXISTS barcode_seeds (
    supplier  TEXT PRIMARY KEY,
    seeded_at TEXT NOT NULL,
    rows      INTEGER NOT NULL
);
"""
BUSY_TIMEOUT_SECONDS = 10
SHOP_BARCODE_LENGTHS = (8, 12, 13)  # EAN-8, UPC-A, EAN-13: what a single retail item carries
CARTON_BARCODE_LENGTH = 14
SUPPLIER_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ./-]{0,39}$")
MAX_TEXT_LENGTH = 200
MAX_SPLIT_INTO = 1000
COLUMNS = "supplier_code, barcode, split_into, description, tower_item, note, updated_at"


@dataclass(frozen=True)
class BarcodeEntry:
    """One product in a supplier's barcode list."""

    supplier_code: str
    barcode: str
    split_into: int | None
    description: str
    tower_item: str
    note: str
    updated_at: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_supplier_code(code: str) -> str:
    cleaned = code.strip()
    if not SUPPLIER_CODE_PATTERN.match(cleaned):
        raise ValidationFailed(
            "Enter the supplier's item code as it is printed on the invoice (letters and digits)."
        )
    return cleaned


def clean_barcode(barcode: str) -> str:
    """A shop barcode, or '' for "not known yet". Raises ValidationFailed with a plain reason."""
    cleaned = re.sub(r"\s+", "", barcode)
    if cleaned == "":
        return ""
    if not cleaned.isdigit():
        raise ValidationFailed(f"'{cleaned}' isn't a barcode. Barcodes are digits only.")
    if len(cleaned) == CARTON_BARCODE_LENGTH:
        raise ValidationFailed(
            f"{cleaned} is a 14-digit code, which is usually on the box or carton. "
            "Scan the single item instead."
        )
    if len(cleaned) not in SHOP_BARCODE_LENGTHS:
        raise ValidationFailed(
            f"{cleaned} is {len(cleaned)} digits long. Shop barcodes are 8, 12 or 13 digits."
        )
    if gtin_check_digit(cleaned[:-1]) != int(cleaned[-1]):
        raise ValidationFailed(
            f"{cleaned} doesn't add up (wrong check digit), so it was mis-scanned or mistyped. "
            "Scan it again."
        )
    return cleaned


def clean_split_into(value: object) -> int | None:
    """Blank or 1 means no split; otherwise a whole number of 2 or more."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    try:
        number = int(str(value).strip())
    except ValueError as error:
        raise ValidationFailed(
            "'Split into' must be a whole number, like 10 for a carton."
        ) from error
    if number < 1 or number > MAX_SPLIT_INTO:
        raise ValidationFailed("'Split into' must be a whole number from 1 up.")
    return None if number == 1 else number


def clean_text(value: object) -> str:
    return str(value or "").strip()[:MAX_TEXT_LENGTH]


class BarcodeStore:
    """Barcode lookups for every supplier, kept in a SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS)

    # -- reading --------------------------------------------------------------------------

    def entries(self, supplier: str) -> list[BarcodeEntry]:
        """Every product for a supplier, ordered by description then code."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"SELECT {COLUMNS} FROM barcodes WHERE supplier = ?"
                " ORDER BY description COLLATE NOCASE, supplier_code",
                (supplier,),
            ).fetchall()
        return [BarcodeEntry(*row) for row in rows]

    def get(self, supplier: str, supplier_code: str) -> BarcodeEntry | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                f"SELECT {COLUMNS} FROM barcodes WHERE supplier = ? AND code_key = ?",
                (supplier, normalize_supplier_code(supplier_code)),
            ).fetchone()
        return BarcodeEntry(*row) if row else None

    def lookup(self, supplier: str) -> dict[str, LookupEntry]:
        """{supplier code: LookupEntry} for the conversion pipeline."""
        return {
            entry.supplier_code: LookupEntry(entry.barcode, entry.split_into)
            for entry in self.entries(supplier)
        }

    # -- writing --------------------------------------------------------------------------

    def save(
        self,
        supplier: str,
        supplier_code: str,
        barcode: str,
        *,
        split_into: object = None,
        description: object = "",
        tower_item: object = "",
        note: object = "",
        keep_existing_details: bool = False,
    ) -> BarcodeEntry:
        """Add or update one product. Raises ValidationFailed with a reason people can act on.

        With keep_existing_details, blank description/tower item/note/split keep what the
        product already had (used by the quick "add barcode" box on an invoice card).
        """
        code = clean_supplier_code(supplier_code)
        clean = clean_barcode(barcode)
        split = clean_split_into(split_into)
        details = {
            "description": clean_text(description),
            "tower_item": clean_text(tower_item),
            "note": clean_text(note),
        }
        key = normalize_supplier_code(code)

        existing = self.get(supplier, code)
        if keep_existing_details and existing is not None:
            for field in details:
                if not details[field]:
                    details[field] = getattr(existing, field)
            if split is None:
                split = existing.split_into
            code = existing.supplier_code

        if clean:
            other = self._code_with_barcode(supplier, clean, key)
            if other is not None:
                raise ValidationFailed(
                    f"{clean} is already saved for {other.supplier_code} "
                    f"({other.description or 'no description'}). Check you have the right item, "
                    "or change that one first."
                )

        updated_at = now_text()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO barcodes (supplier, code_key, supplier_code, barcode, split_into,"
                " description, tower_item, note, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (supplier, code_key) DO UPDATE SET"
                " supplier_code = excluded.supplier_code, barcode = excluded.barcode,"
                " split_into = excluded.split_into, description = excluded.description,"
                " tower_item = excluded.tower_item, note = excluded.note,"
                " updated_at = excluded.updated_at",
                (
                    supplier,
                    key,
                    code,
                    clean,
                    split,
                    details["description"],
                    details["tower_item"],
                    details["note"],
                    updated_at,
                ),
            )
        return BarcodeEntry(
            code,
            clean,
            split,
            details["description"],
            details["tower_item"],
            details["note"],
            updated_at,
        )

    def delete(self, supplier: str, supplier_code: str) -> bool:
        """Remove one product. Returns False if it wasn't there."""
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "DELETE FROM barcodes WHERE supplier = ? AND code_key = ?",
                (supplier, normalize_supplier_code(supplier_code)),
            )
        return cursor.rowcount > 0

    def _code_with_barcode(
        self, supplier: str, barcode: str, except_key: str
    ) -> BarcodeEntry | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                f"SELECT {COLUMNS} FROM barcodes"
                " WHERE supplier = ? AND barcode = ? AND code_key != ? LIMIT 1",
                (supplier, barcode, except_key),
            ).fetchone()
        return BarcodeEntry(*row) if row else None

    # -- first run ------------------------------------------------------------------------

    def is_seeded(self, supplier: str) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT 1 FROM barcode_seeds WHERE supplier = ?", (supplier,)
            ).fetchone()
        return row is not None

    def seed_from_csv(self, supplier: str, path: Path) -> int | None:
        """Copy a lookup CSV in, once per supplier. Returns rows copied, or None if skipped.

        Skipped when this supplier was already seeded or the file doesn't exist. Raises
        ValidationFailed (and records nothing) if the file is unreadable, so a fixed file is
        picked up on the next start.
        """
        if self.is_seeded(supplier) or not path.exists():
            return None
        rows = read_lookup_rows(path, keep_blank=True)
        updated_at = now_text()
        with closing(self._connect()) as connection, connection:
            for row in rows:
                connection.execute(
                    "INSERT OR IGNORE INTO barcodes (supplier, code_key, supplier_code, barcode,"
                    " split_into, description, tower_item, note, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        supplier,
                        normalize_supplier_code(row.supplier_code),
                        row.supplier_code,
                        row.barcode,
                        row.split_into,
                        row.description,
                        row.tower_item,
                        row.note,
                        updated_at,
                    ),
                )
            connection.execute(
                "INSERT INTO barcode_seeds (supplier, seeded_at, rows) VALUES (?, ?, ?)",
                (supplier, updated_at, len(rows)),
            )
        return len(rows)
