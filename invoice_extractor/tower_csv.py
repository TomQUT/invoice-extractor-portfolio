# Frozen format: Tower import templates depend on this. Do not change.
#
# Every supplier's Tower "Invoice Arrivals" import template is set up once against this exact
# layout. Changing a column name, the column order, the date format, the number format, the
# delimiter, the encoding or the line endings breaks every template in every store at once.
# tests/test_tower_format.py fails if any of it changes.
# Columns 1-8 were verified byte-for-byte against a CSV that Tower Retailer imported successfully
# (Cost Inc GST with 4 dp, RRP with 2 dp, CRLF, no BOM). Columns 9-12 were added on the end so
# template mappings for 1-8 keep working. Tower templates map "Cost Price" to column 6: given an
# inc-GST cost, Tower keeps it as invoiced. Given an ex-GST cost ("Cost Ex-Tax Price"), Tower adds
# 10% to every line, GST-free ones too, so column 9 is for reference and checks only. Columns
# 10-12 ("Freight", "Total GST Amount", "Total Invoice Amount", Row/Value 2) carry the printed
# invoice figures.
"""The one and only Tower CSV writer.

Profiles produce ``TowerRow`` objects. This module turns them into text. All formatting (date,
quantity, money) lives here and nowhere else.
"""

from __future__ import annotations

import csv
import datetime
import io
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TextIO

# Matches Tower's official "Sample Invoice.csv". A tuple, so it cannot be modified at runtime.
TOWER_COLUMNS: tuple[str, ...] = (
    "Invoice Date",
    "Invoice Number",
    "Item Code",
    "Description",
    "Quantity",
    "Cost Inc GST",
    "RRP",
    "Barcode",
    "Cost Ex GST",
    "Freight Inc GST",
    "Total GST",
    "Total Inc GST",
)
# The last three columns hold invoice totals, repeated on every line (Tower reads them from one
# row: Row/Value 2 in the template). The others come from TowerRow.
TOTALS_COLUMNS: tuple[str, ...] = TOWER_COLUMNS[-3:]
ROW_COLUMNS: tuple[str, ...] = TOWER_COLUMNS[: -len(TOTALS_COLUMNS)]

TOWER_DATE_FORMAT = "%d/%m/%Y"
TOWER_DELIMITER = ","
# CRLF: Tower runs on Windows and RFC 4180 specifies CRLF. The golden file locks this in.
TOWER_LINE_TERMINATOR = "\r\n"
# Plain UTF-8. "utf-8-sig" would add a BOM, which Tower reads as part of the first header name.
TOWER_ENCODING = "utf-8"
MONEY_QUANTUM = Decimal("0.01")  # RRP
# Cost Inc GST has 4 decimal places, as in a CSV Tower has accepted. Unit costs of outers
# (e.g. 37.420 x 1.1 / 12 = 3.430166...) need the extra precision to stay accurate.
COST_QUANTUM = Decimal("0.0001")


@dataclass(frozen=True)
class TowerRow:
    """One line of the Tower CSV. Field order matches ``ROW_COLUMNS`` exactly."""

    invoice_date: datetime.date
    invoice_number: str
    item_code: str
    description: str
    quantity: Decimal  # negative for credits / returns
    cost_inc_gst: Decimal  # UNIT cost including GST, unrounded; rounded only when written
    rrp: Decimal | None  # None = leave Tower's existing RRP alone
    barcode: str  # text, written exactly as received
    cost_ex_gst: Decimal | None = None  # UNIT cost excluding GST, unrounded; blank if unknown


@dataclass(frozen=True)
class InvoiceTotals:
    """Whole-invoice figures written on every line. None is written as a blank."""

    freight_inc_gst: Decimal | None = None  # fees and levies incl. GST, e.g. a surcharge; 0 if none
    gst: Decimal | None = None
    total_inc_gst: Decimal | None = None


def format_date(value: datetime.date) -> str:
    """Format a date as DD/MM/YYYY."""
    return value.strftime(TOWER_DATE_FORMAT)


def format_money(value: Decimal) -> str:
    """Round half-up to 2 decimal places, e.g. Decimal('2.0475') -> '2.05'. Used for RRP."""
    return str(value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP))


def format_cost(value: Decimal) -> str:
    """Round half-up to 4 decimal places, e.g. Decimal('3.430166') -> '3.4302'."""
    return str(value.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP))


def format_quantity(value: Decimal) -> str:
    """Whole quantities as integers ('24', '-3'); fractional ones without trailing zeros."""
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def format_optional_money(value: Decimal | None) -> str:
    """Blank when there is no value, otherwise 2 dp money."""
    if value is None:
        return ""
    return format_money(value)


def format_optional_cost(value: Decimal | None) -> str:
    """Blank when there is no value, otherwise 4 dp cost."""
    if value is None:
        return ""
    return format_cost(value)


def totals_to_fields(totals: InvoiceTotals | None) -> list[str]:
    """The three invoice-total fields, in ``TOTALS_COLUMNS`` order."""
    if totals is None:
        totals = InvoiceTotals()
    return [
        format_optional_money(totals.freight_inc_gst),
        format_optional_money(totals.gst),
        format_optional_money(totals.total_inc_gst),
    ]


def row_to_fields(row: TowerRow) -> list[str]:
    """Turn one TowerRow into its text fields, in ``ROW_COLUMNS`` order."""
    return [
        format_date(row.invoice_date),
        row.invoice_number,
        row.item_code,
        row.description,
        format_quantity(row.quantity),
        format_cost(row.cost_inc_gst),
        format_optional_money(row.rrp),
        row.barcode,
        format_optional_cost(row.cost_ex_gst),
    ]


def write_tower_csv(
    rows: Iterable[TowerRow], stream: TextIO, totals: InvoiceTotals | None = None
) -> None:
    """Write the header and one line per row to an already-open text stream.

    Open files with ``newline=""`` and ``encoding=TOWER_ENCODING`` so the csv module controls
    line endings and no BOM is added.
    """
    writer = csv.writer(
        stream,
        delimiter=TOWER_DELIMITER,
        lineterminator=TOWER_LINE_TERMINATOR,
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writerow(TOWER_COLUMNS)
    total_fields = totals_to_fields(totals)
    for row in rows:
        writer.writerow(row_to_fields(row) + total_fields)


def tower_csv_bytes(rows: Iterable[TowerRow], totals: InvoiceTotals | None = None) -> bytes:
    """Return the CSV as bytes, used by the web app for in-memory downloads."""
    buffer = io.StringIO(newline="")
    write_tower_csv(rows, buffer, totals)
    return buffer.getvalue().encode(TOWER_ENCODING)
