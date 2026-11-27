"""The barcode lists: supplier code -> the barcode Tower knows the item by.

Kept in the database (PostgreSQL in the shop) next to the CSV history. The Barcodes page and the
"add barcode" boxes on blocked invoice cards edit it. A new database starts with the lists in
db/seed_barcodes.sql (see web/database.py); after that the database is the list that counts.

Supplier codes are keyed ignoring leading zeros, so 1331 and 001331 are the same product.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Engine, func, select

from invoice_extractor.barcode_lookup import LookupEntry, normalize_supplier_code
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.validation import gtin_check_digit
from web.database import barcodes

SHOP_BARCODE_LENGTHS = (8, 12, 13)  # EAN-8, UPC-A, EAN-13: what a single retail item carries
CARTON_BARCODE_LENGTH = 14
SUPPLIER_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ./-]{0,39}$")
MAX_TEXT_LENGTH = 200
MAX_SPLIT_INTO = 1000
ENTRY_COLUMNS = (
    barcodes.c.supplier_code,
    barcodes.c.barcode,
    barcodes.c.split_into,
    barcodes.c.description,
    barcodes.c.tower_item,
    barcodes.c.note,
    barcodes.c.updated_at,
)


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
    """Barcode lists for every supplier, kept in the database."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # -- reading --------------------------------------------------------------------------

    def entries(self, supplier: str) -> list[BarcodeEntry]:
        """Every product for a supplier, ordered by description then code."""
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(*ENTRY_COLUMNS)
                .where(barcodes.c.supplier == supplier)
                .order_by(func.lower(barcodes.c.description), barcodes.c.supplier_code)
            ).all()
        return [BarcodeEntry(*row) for row in rows]

    def get(self, supplier: str, supplier_code: str) -> BarcodeEntry | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                select(*ENTRY_COLUMNS).where(
                    barcodes.c.supplier == supplier,
                    barcodes.c.code_key == normalize_supplier_code(supplier_code),
                )
            ).first()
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

        values = {
            "supplier_code": code,
            "barcode": clean,
            "split_into": split,
            **details,
            "updated_at": now_text(),
        }
        with self.engine.begin() as connection:
            updated = connection.execute(
                barcodes.update()
                .where(barcodes.c.supplier == supplier, barcodes.c.code_key == key)
                .values(**values)
            )
            if updated.rowcount == 0:
                connection.execute(
                    barcodes.insert().values(supplier=supplier, code_key=key, **values)
                )
        return BarcodeEntry(
            code,
            clean,
            split,
            details["description"],
            details["tower_item"],
            details["note"],
            values["updated_at"],
        )

    def delete(self, supplier: str, supplier_code: str) -> bool:
        """Remove one product. Returns False if it wasn't there."""
        with self.engine.begin() as connection:
            result = connection.execute(
                barcodes.delete().where(
                    barcodes.c.supplier == supplier,
                    barcodes.c.code_key == normalize_supplier_code(supplier_code),
                )
            )
        return result.rowcount > 0

    def _code_with_barcode(
        self, supplier: str, barcode: str, except_key: str
    ) -> BarcodeEntry | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                select(*ENTRY_COLUMNS)
                .where(
                    barcodes.c.supplier == supplier,
                    barcodes.c.barcode == barcode,
                    barcodes.c.code_key != except_key,
                )
                .limit(1)
            ).first()
        return BarcodeEntry(*row) if row else None
