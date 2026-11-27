"""Per-product fixes from the barcode list: barcodes the invoice doesn't print, and case splits.

Some suppliers print only their own product code (Coca-Cola's "Material No.", Campbells'
"ITM NO."), but Tower arrives those invoices by barcode. The web app keeps a barcode list per
supplier in its database (web/barcode_store.py), edited on the Barcodes page, and passes it to
the pipeline as {supplier code: LookupEntry}.

``split_into`` is for lines the supplier invoices as one unit that Tower stocks as several: a
cigarette carton of 10 packs, a cube of 30 cans. The row's quantity is multiplied by it, and its
unit cost and RRP divided by it.

Supplier codes are matched ignoring leading zeros, because Excel drops them (001331 -> 1331).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from invoice_extractor.tower_csv import TowerRow


@dataclass(frozen=True)
class LookupEntry:
    """What the barcode list knows about one supplier code."""

    barcode: str = ""
    split_into: int | None = None


def normalize_supplier_code(code: str) -> str:
    """The form codes are compared in: trimmed, upper case, leading zeros ignored."""
    cleaned = code.strip().upper()
    if cleaned.isdigit():
        return cleaned.lstrip("0") or "0"
    return cleaned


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
