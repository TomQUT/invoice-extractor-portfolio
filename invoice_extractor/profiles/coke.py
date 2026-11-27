"""Read Coca-Cola Europacific Partners Australia's case-based tax invoices."""

from __future__ import annotations

import re
from decimal import Decimal

from invoice_extractor.conversions import add_gst, parse_date, parse_decimal, unit_cost
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.models import RawInvoice, RawLine
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.tower_csv import TowerRow

SUPPLIER_NAME = "Coca-Cola Europacific Partners Australia"
DOCUMENT_TYPE = "Tax Invoice"
INVOICE_NUMBER = re.compile(r"\bCUSTOMER\s*\d+\s+INVOICE\s+(\d+)\b", re.IGNORECASE)
INVOICE_DATE = re.compile(r"\bDate\s+(\d{1,2}/\d{1,2}/\d{4})\s+Customer Order No\b", re.IGNORECASE)
MONEY = r"-?\$?\d[\d,]*\.\d{2,4}"
CASE_ROW = re.compile(
    rf"\s*(?P<quantity>-?\d+)\s+(?:(?P<description>.+?)\s+)?(?P<item_code>\d{{6}})\s+"
    rf"(?P<gst>\d+(?:\.\d+)?)%\s+{MONEY}\s+(?P<price>{MONEY})(?:\s*#)?\s+"
    rf"(?P<extended>{MONEY})\s*"
)
CASE_PACK = re.compile(
    r"^\d+(?:\.\d+)?\s+\S+\s+(?:(?P<bundles>\d+)?X|IB)(?P<units>\d+)\b", re.IGNORECASE
)
TABLE_ENDS = ("Product Total", "Promotional Price", "BPAY", "TAXABLE ITEM TOTAL")


def read_field(pattern: re.Pattern[str], text: str, field: str) -> str:
    match = pattern.search(text)
    if match is None:
        raise ValidationFailed(f"Could not find the {field} on the Coca-Cola invoice.")
    return match[1]


def read_total(label: str, text: str) -> str:
    # The negative lookbehind keeps TAXABLE ITEM TOTAL separate from NON-TAXABLE ITEM TOTAL.
    pattern = re.compile(rf"(?<![\w-]){label}\s*\$\s*({MONEY})", re.IGNORECASE)
    return read_field(pattern, text, label.lower())


def product_tables(invoice_text: str) -> list[list[str]]:
    """Return the body of each product table. The terms page has no table header."""
    tables: list[list[str]] = []
    table: list[str] | None = None
    for line in invoice_text.splitlines():
        text = line.strip()
        if "Material No." in text and "Tax Rate" in text:
            table = []
            tables.append(table)
        elif text.startswith(("===== PAGE ", *TABLE_ENDS)):
            table = None
        elif table is not None and text and not text.startswith("Case "):
            table.append(text)
    return tables


def read_product_lines(table: list[str]) -> list[RawLine]:
    """Read each case row, including descriptions printed around the numeric row."""
    lines: list[RawLine] = []
    index = 0
    while index < len(table):
        text = table[index]
        row = CASE_ROW.fullmatch(text)
        if row is not None and row["description"]:
            description = row["description"]
        elif row is None and CASE_PACK.match(text) and index + 1 < len(table):
            index += 1
            row = CASE_ROW.fullmatch(table[index])
            if row is None or row["description"]:
                raise ValidationFailed("Could not match a wrapped Coca-Cola product to its prices.")
            description = text
            if index + 1 < len(table) and table[index + 1][0].isalpha():
                index += 1
                description = f"{description} {table[index]}"
        else:
            raise ValidationFailed("Could not read a product row in this Coca-Cola invoice layout.")

        extended = parse_decimal(row["extended"], "extended case price")
        gst = parse_decimal(row["gst"], "GST rate")
        lines.append(
            RawLine(
                description=" ".join(description.split()),
                item_code=row["item_code"],
                barcode="",
                quantity=row["quantity"],
                line_total_ex_gst=row["extended"],
                line_total_inc_gst=str(add_gst(extended, gst)),
                unit_price_ex_gst=row["price"],
                extra={"gst_rate": row["gst"]},
            )
        )
        index += 1
    return lines


class CokeReader:
    """Extract the printed case prices and quantities using the invoice's column layout."""

    def extract(self, invoice_text: str, profile: InvoiceProfile) -> RawInvoice:
        if not profile.looks_like(invoice_text):
            raise ValidationFailed("Choose a Coca-Cola Europacific Partners Australia tax invoice.")

        invoice_number = read_field(INVOICE_NUMBER, invoice_text, "invoice number")
        invoice_date = read_field(INVOICE_DATE, invoice_text, "invoice date")
        lines = tuple(
            line for table in product_tables(invoice_text) for line in read_product_lines(table)
        )
        if not lines:
            raise ValidationFailed("Could not find a product table on the Coca-Cola invoice.")

        taxable = parse_decimal(
            read_total("TAXABLE ITEM TOTAL", invoice_text), "taxable item total"
        )
        non_taxable = parse_decimal(
            read_total("NON-TAXABLE ITEM TOTAL", invoice_text), "non-taxable item total"
        )
        return RawInvoice(
            document_type=DOCUMENT_TYPE,
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            total_ex_gst=str(taxable + non_taxable),
            total_inc_gst=read_total("TOTAL AMOUNT", invoice_text),
            lines=lines,
        )


class CokeProfile(InvoiceProfile):
    id = "coke"
    display_name = "Coca-Cola Europacific Partners"
    local_reader = CokeReader()
    # Coke invoices print only Material Numbers, and Tower arrives Coca-Cola by barcode, so the
    # barcodes come from the barcode list (Barcodes page).
    requires_barcodes = True

    def looks_like(self, text: str) -> bool:
        normalized = " ".join(text.casefold().split())
        return SUPPLIER_NAME.casefold() in normalized and DOCUMENT_TYPE.casefold() in normalized

    def to_tower_rows(self, raw: RawInvoice) -> list[TowerRow]:
        date = parse_date(raw.invoice_date)
        rows: list[TowerRow] = []
        for line in raw.lines:
            cases = parse_decimal(line.quantity, f"case quantity for item {line.item_code}")
            if cases == 0:
                continue

            pack = CASE_PACK.match(line.description)
            if pack is None:
                raise ValidationFailed(f"Could not read the case size for item {line.item_code}.")
            units = Decimal(pack["bundles"] or "1") * Decimal(pack["units"])
            if units <= 0:
                raise ValidationFailed(f"The case size for item {line.item_code} must be positive.")

            price = parse_decimal(line.unit_price_ex_gst, f"case price for item {line.item_code}")
            gst = parse_decimal(
                line.extra.get("gst_rate", ""), f"GST rate for item {line.item_code}"
            )
            rows.append(
                TowerRow(
                    invoice_date=date,
                    invoice_number=raw.invoice_number,
                    item_code=line.item_code,
                    description=line.description,
                    quantity=cases * units,
                    cost_inc_gst=unit_cost(add_gst(price, gst), units),
                    rrp=None,
                    barcode=line.barcode,
                    cost_ex_gst=unit_cost(price, units),
                )
            )
        return rows
