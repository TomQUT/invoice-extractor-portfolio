"""The Distributors Brisbane: tax invoice profile.

Layout notes, and the reasons behind every rule here, are in docs/distributors-layout.md.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from invoice_extractor.conversions import (
    ZERO,
    add_gst,
    is_blank,
    parse_date,
    parse_decimal,
    parse_optional_decimal,
    unit_cost,
)
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.models import RawInvoice, RawLine
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.tower_csv import TowerRow

# Text that only appears on this supplier's invoices. Compared with all whitespace removed,
# because the PDF letter-spaces many labels ("D o c u m e n t N o").
SUPPLIER_MARKERS: tuple[str, ...] = (
    "thedistributorsbrisbane",
    "distbris.com.au",
    "thedistributorsbrisbane.com.au",
)

SOLD_AS_OUTER = "OUTER"
# Words in the document title that mean every line is a credit / return.
CREDIT_DOCUMENT_WORDS: tuple[str, ...] = ("credit", "adjustment", "return")

PROMPT_INSTRUCTIONS = """\
These are tax invoices from "The Distributors Brisbane Pty Ltd". Many labels are printed with
spaces between the letters, for example "D o c u m e n t N o :" means "Document No:".

Header (copy once, from the first page):
- document_type: the document title, e.g. "Tax Invoice" (or "Credit Note" / "Adjustment Note").
- invoice_number: the number after "Document No:".
- invoice_date: the date after "Transaction Date:", as printed (e.g. "2 Sep 2026"). NOT the
  "Payment Due" date.
- order_number: the number after "Please Reference Your Order Number:".
- non_taxable_amount and taxable_amount: from the footer on the last page.
- total_inc_gst: the number after "Total Inc GST" in the footer. NOT "Account Balance".
- total_ex_gst: leave "" (this supplier does not print it as one number).

Item table columns, left to right: Item Description, Qty Shipped, Qty Short, Barcode,
Item Code, RRP, Sold As, Units per Outer, GST, Promo, Price ex Levy, Levy, Price inc Levy,
Ext Cost inc Levy, GST $, Ext Cost inc GST.
- Promo and Levy are often blank, so count from the RIGHT: on every item line the LAST number
  is line_total_inc_gst, the second-last is the GST $ amount (do not copy it), the
  THIRD-last is line_total_ex_gst, and the FOURTH-last is unit_price_ex_gst (the
  "Price inc Levy" column, 3 decimals, e.g. "37.420").
- quantity: Qty Shipped, the first number with 3 decimals after the description.
- qty_short: only printed when stock was short. Then the line shows two 3-decimal numbers
  before the barcode, and the second one is qty_short. Otherwise "".
- item_code: the 4 to 6 digit code just before the RRP. Keep leading zeros (e.g. "01234").
- barcode: the 8 to 14 digit number before the item code. If that barcode column is empty,
  use "". For example, after Qty Shipped, `1.000 71999 0.00 OUTER` has item_code "71999",
  barcode "", and RRP "0.00".
- rrp: the 2-decimal number after the item code. If words such as "OUT OF STOCK",
  "SUPPLIER LATE" or "Deleted" are printed there instead, copy those words into "status" and
  set rrp to "".
- sold_as: "UNIT" or "OUTER". units_per_outer: the whole number after it.
- gst_rate: "10.00" or "0.00".
- Copy lines with Qty Shipped "0.000" too. Do not drop them.

Lines inside the table that are NOT items:
- Remarks under an item, such as "PRICE RISE - 01/03/26" or a message like "OUTER SAYS 12
  INSTEAD OF 10": put the remark text in the "note" of the item ABOVE. Do not add it to the
  description.
- A line holding only more product words (a size, a flavour, contents) continues the
  description of the item above. Join it to that description.
- Skip the office hours / credit card fees notice and "(Inzant PO#...)" references.
- "Service Handling Fee" (and any freight/delivery charge) goes in "charges": total_ex_gst is
  its first number and total_inc_gst its last number.
"""

JSON_SCHEMA: dict[str, Any] = {
    "document_type": "Tax Invoice",
    "invoice_number": "<Document No>",
    "invoice_date": "<Transaction Date as printed>",
    "order_number": "<order number>",
    "non_taxable_amount": "<Non Taxable Amount>",
    "taxable_amount": "<Taxable Amount>",
    "total_ex_gst": "",
    "total_inc_gst": "<Total Inc GST>",
    "lines": [
        {
            "description": "<Item Description, wrapped lines joined>",
            "quantity": "<Qty Shipped>",
            "qty_short": "<Qty Short or empty>",
            "barcode": "<Barcode or empty>",
            "item_code": "<Item Code>",
            "rrp": "<RRP or empty>",
            "status": "<OUT OF STOCK / SUPPLIER LATE / Deleted, or empty>",
            "sold_as": "<UNIT or OUTER>",
            "units_per_outer": "<Units per Outer>",
            "gst_rate": "<GST rate>",
            "unit_price_ex_gst": "<Price inc Levy>",
            "line_total_ex_gst": "<Ext Cost inc Levy>",
            "line_total_inc_gst": "<Ext Cost inc GST>",
            "note": "<remark printed under the item, or empty>",
        }
    ],
    "charges": [
        {
            "description": "<e.g. Service Handling Fee>",
            "total_ex_gst": "<amount ex GST>",
            "total_inc_gst": "<amount inc GST>",
        }
    ],
}


def remove_whitespace(text: str) -> str:
    """Lower-case the text and drop every space and newline."""
    return "".join(text.split()).lower()


def is_credit_document(document_type: str) -> bool:
    """True when the document title says it is a credit, adjustment or return."""
    title = document_type.lower()
    for word in CREDIT_DOCUMENT_WORDS:
        if word in title:
            return True
    return False


def describe_line(line: RawLine) -> str:
    """Short label for error messages, e.g. "item 01234 (FAKE CHOC BAR 50G)"."""
    return f"item {line.item_code or '?'} ({line.description or 'no description'})"


def retail_units_per_sold_unit(line: RawLine) -> Decimal:
    """How many retail units one 'Sold As' unit contains. An OUTER holds Units-per-Outer."""
    sold_as = line.extra.get("sold_as", "").strip().upper()
    if sold_as != SOLD_AS_OUTER:
        return Decimal(1)

    units_text = line.extra.get("units_per_outer", "")
    units = parse_decimal(units_text, f"units per outer for {describe_line(line)}")
    if units <= ZERO:
        raise ValidationFailed(f"The units per outer for {describe_line(line)} is not positive.")
    return units


def line_is_negative(line: RawLine) -> bool:
    """True when a printed line total is negative (a returned / credited line)."""
    label = describe_line(line)
    for total_text in (line.line_total_inc_gst, line.line_total_ex_gst):
        total = parse_optional_decimal(total_text, f"line total for {label}")
        if total is not None and total < ZERO:
            return True
    return False


def cost_per_retail_unit(line: RawLine, retail_units: Decimal, retail_quantity: Decimal) -> Decimal:
    """Unit cost inc GST for one retail unit.

    Preferred: Price inc Levy (per Sold As unit, ex GST, 3 dp) plus GST, divided by the retail
    units in it. This matches CSVs Tower has accepted, and is more precise than dividing the
    line total, which the supplier has already rounded to cents.
    Fallback when no unit price was copied: line total inc GST / retail quantity.
    """
    label = describe_line(line)
    if is_blank(line.unit_price_ex_gst):
        return unit_cost(line_total_inc_gst(line), retail_quantity)

    unit_price_ex_gst = parse_decimal(line.unit_price_ex_gst, f"unit price for {label}")
    gst_rate = parse_decimal(line.extra.get("gst_rate", ""), f"GST rate for {label}")
    return add_gst(abs(unit_price_ex_gst), gst_rate) / retail_units


def cost_ex_gst_per_retail_unit(
    line: RawLine, retail_units: Decimal, retail_quantity: Decimal
) -> Decimal:
    """Unit cost ex GST for one retail unit, worked out the same way as the inc-GST cost."""
    label = describe_line(line)
    if not is_blank(line.unit_price_ex_gst):
        unit_price_ex_gst = parse_decimal(line.unit_price_ex_gst, f"unit price for {label}")
        return abs(unit_price_ex_gst) / retail_units
    if not is_blank(line.line_total_ex_gst):
        total_ex_gst = parse_decimal(line.line_total_ex_gst, f"line total for {label}")
        return unit_cost(total_ex_gst, retail_quantity)
    gst_rate = parse_decimal(line.extra.get("gst_rate", ""), f"GST rate for {label}")
    return unit_cost(line_total_inc_gst(line), retail_quantity) / (1 + gst_rate / 100)


def line_total_inc_gst(line: RawLine) -> Decimal:
    """The printed inc-GST line total, or the ex-GST total plus GST when inc is not printed."""
    label = describe_line(line)
    if not is_blank(line.line_total_inc_gst):
        return parse_decimal(line.line_total_inc_gst, f"line total inc GST for {label}")

    total_ex_gst = parse_decimal(line.line_total_ex_gst, f"line total for {label}")
    gst_rate = parse_decimal(line.extra.get("gst_rate", ""), f"GST rate for {label}")
    return add_gst(total_ex_gst, gst_rate)


def parse_rrp(line: RawLine) -> Decimal | None:
    """RRP per retail unit. Blank, zero or a status word gives None, so Tower keeps its RRP."""
    try:
        rrp = parse_optional_decimal(line.extra.get("rrp", ""), "RRP")
    except ValidationFailed:
        # A status word ("OUT OF STOCK") copied into the RRP column is not a price.
        return None
    if rrp is None or rrp == ZERO:
        return None
    return rrp


class DistributorsProfile(InvoiceProfile):
    """Tax invoices from The Distributors Brisbane."""

    id = "distributors"
    display_name = "The Distributors Brisbane"
    prompt_instructions = PROMPT_INSTRUCTIONS
    json_schema = JSON_SCHEMA

    def looks_like(self, text: str) -> bool:
        """True if any supplier marker appears in the text."""
        compact_text = remove_whitespace(text)
        for marker in SUPPLIER_MARKERS:
            if marker in compact_text:
                return True
        return False

    def printed_total_ex_gst(self, raw: RawInvoice) -> Decimal | None:
        """Non Taxable + Taxable Amount: this supplier prints the ex-GST total in parts."""
        if not is_blank(raw.total_ex_gst):
            return parse_decimal(raw.total_ex_gst, "invoice total ex GST")

        non_taxable = parse_optional_decimal(
            raw.extra.get("non_taxable_amount", ""), "non taxable amount"
        )
        taxable = parse_optional_decimal(raw.extra.get("taxable_amount", ""), "taxable amount")
        if non_taxable is None or taxable is None:
            return None
        return non_taxable + taxable

    def to_tower_rows(self, raw: RawInvoice) -> list[TowerRow]:
        """One row per shipped line, in retail units, with unit cost inc GST."""
        if is_blank(raw.invoice_number):
            raise ValidationFailed("The invoice number (Document No) is missing.")
        invoice_date = parse_date(raw.invoice_date)
        whole_document_is_credit = is_credit_document(raw.document_type)

        rows: list[TowerRow] = []
        for line in raw.lines:
            row = self.line_to_row(line, raw.invoice_number, invoice_date, whole_document_is_credit)
            if row is not None:
                rows.append(row)
        return rows

    def line_to_row(
        self,
        line: RawLine,
        invoice_number: str,
        invoice_date: datetime.date,
        whole_document_is_credit: bool,
    ) -> TowerRow | None:
        """Convert one line. Returns None for lines where nothing was shipped."""
        label = describe_line(line)
        quantity_shipped = parse_decimal(line.quantity, f"quantity for {label}")
        if quantity_shipped == ZERO:
            # Short-shipped / out of stock: nothing arrived, so nothing to receive in Tower.
            return None

        retail_units = retail_units_per_sold_unit(line)
        retail_quantity = abs(quantity_shipped) * retail_units
        unit_cost_inc_gst = cost_per_retail_unit(line, retail_units, retail_quantity)

        is_credit = whole_document_is_credit or quantity_shipped < ZERO or line_is_negative(line)
        signed_quantity = retail_quantity
        if is_credit:
            signed_quantity = -retail_quantity

        return TowerRow(
            invoice_date=invoice_date,
            invoice_number=invoice_number,
            item_code=line.item_code,
            description=line.description,
            quantity=signed_quantity,
            cost_inc_gst=unit_cost_inc_gst,
            rrp=parse_rrp(line),
            barcode=line.barcode,
            cost_ex_gst=cost_ex_gst_per_retail_unit(line, retail_units, retail_quantity),
        )
