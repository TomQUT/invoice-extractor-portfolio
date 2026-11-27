"""Read the fixed-width product tables on Campbell's tax invoices."""

from __future__ import annotations

import re
from decimal import Decimal

from invoice_extractor.conversions import parse_date, parse_decimal, unit_cost
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.models import RawCharge, RawInvoice, RawLine
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.tower_csv import TowerRow

MONEY = r"-?\d[\d,]*\.\d{2,4}"
INVOICE_TOTAL = re.compile(
    rf"\bTAX INVOICE\s+No\.\s+(?P<number>\d+)\s+TOTAL\s+\$?\s*(?P<total>{MONEY})",
    re.IGNORECASE,
)
INVOICE_DATE = re.compile(r"\bSHIP\s*&\s*BILL TO:\s+(\d{1,2}/\d{1,2}/\d{4})\s+TX:", re.IGNORECASE)
GST_TOTAL = re.compile(rf"\bGST INCLUDED ABOVE\s+\$?\s*({MONEY})", re.IGNORECASE)
ROW = re.compile(
    rf"\d+\s+(?P<code>\d{{6}})\s+(?P<description>.+?)\s+(?P<pack_size>\d+)\s+"
    rf"(?P<inc_price>{MONEY})\s+(?P<ex_price>{MONEY})\s+{MONEY}\s+(?P<gst>{MONEY})\s+"
    rf"(?P<unit>CS|EA)\s+-?\d+\s+(?P<quantity>-?\d+)\s+(?:[SB*]\s+)?"
    rf"(?P<extended>{MONEY}|O\.O\.S)\s+(?P<rrp>{MONEY})(?:\s+(?P<reason>O\.O\.S|SHORT|ADDED))?"
)
CHARGE_DESCRIPTIONS = frozenset({"MASTERCARD", "VISA SURCHARGE", "FUEL LEVY"})


def read_item_table(invoice_text: str) -> tuple[tuple[RawLine, ...], tuple[RawCharge, ...]]:
    lines: list[RawLine] = []
    charges: list[RawCharge] = []
    in_table = False
    for line in invoice_text.splitlines():
        text = line.strip()
        if INVOICE_TOTAL.match(text):
            break
        if text.startswith("===== PAGE "):
            in_table = False
        elif text.startswith("ITM NO.") and "SUP QTY" in text:
            in_table = True
        elif in_table and text and not text.startswith("-------"):
            row = ROW.fullmatch(text)
            if row is None:
                raise ValidationFailed("Could not read a product row in this Campbell's invoice.")

            description = " ".join(row["description"].split())
            extended = row["extended"]
            if extended == "O.O.S":
                if row["quantity"] != "0":
                    raise ValidationFailed(
                        f"Out-of-stock item {row['code']} has a supply quantity."
                    )
                extended = "0.00"
            total_inc = parse_decimal(extended, "extended price")
            total_ex = total_inc - parse_decimal(row["gst"], "line GST")
            if description.upper() in CHARGE_DESCRIPTIONS:
                charges.append(RawCharge(description, str(total_ex), extended))
            else:
                lines.append(
                    RawLine(
                        description=description,
                        item_code=row["code"],
                        barcode="",
                        quantity=row["quantity"],
                        line_total_ex_gst=str(total_ex),
                        line_total_inc_gst=extended,
                        unit_price_ex_gst=row["ex_price"],
                        note=row["reason"] or "",
                        extra={
                            "unit_of_sale": row["unit"],
                            "pack_size": row["pack_size"],
                            "unit_price_inc_gst": row["inc_price"],
                            "rrp": row["rrp"],
                        },
                    )
                )
    return tuple(lines), tuple(charges)


class CampbellsReader:
    """Extract quantities and prices directly from the printed invoice fields."""

    def extract(self, invoice_text: str, profile: InvoiceProfile) -> RawInvoice:
        if not profile.looks_like(invoice_text):
            raise ValidationFailed("Choose a Campbell's tax invoice.")

        invoice = INVOICE_TOTAL.search(invoice_text)
        date = INVOICE_DATE.search(invoice_text)
        gst = GST_TOTAL.search(invoice_text)
        if invoice is None or date is None or gst is None:
            raise ValidationFailed("Could not read the Campbell's invoice number, date or totals.")

        lines, charges = read_item_table(invoice_text)
        if not lines:
            raise ValidationFailed("Could not find any stock lines on the Campbell's invoice.")

        total_inc = parse_decimal(invoice["total"], "invoice total")
        total_ex = total_inc - parse_decimal(gst[1], "invoice GST")
        return RawInvoice(
            document_type="Tax Invoice",
            invoice_number=invoice["number"],
            invoice_date=date[1],
            total_ex_gst=str(total_ex),
            total_inc_gst=invoice["total"],
            lines=lines,
            charges=charges,
        )


class CampbellsProfile(InvoiceProfile):
    id = "campbells"
    display_name = "Campbell's"
    local_reader = CampbellsReader()
    # Campbells invoices print only ITM NO., so barcodes come from the barcode list (Barcodes page).
    requires_barcodes = True

    def looks_like(self, text: str) -> bool:
        normalized = text.upper()
        return "CAMPBELLS" in normalized and "ITM NO." in normalized

    def to_tower_rows(self, raw: RawInvoice) -> list[TowerRow]:
        date = parse_date(raw.invoice_date)
        rows: list[TowerRow] = []
        for line in raw.lines:
            supplied = parse_decimal(line.quantity, f"supplied quantity for item {line.item_code}")
            if supplied == 0:
                continue

            retail_units = Decimal(1)
            if line.extra["unit_of_sale"] == "CS":
                retail_units = Decimal(line.extra["pack_size"])
                if retail_units <= 0:
                    raise ValidationFailed(f"Case size must be positive for item {line.item_code}.")
            price = parse_decimal(
                line.extra["unit_price_inc_gst"], f"GST-inclusive price for item {line.item_code}"
            )
            price_ex_gst = parse_decimal(
                line.unit_price_ex_gst, f"GST-exclusive price for item {line.item_code}"
            )
            rows.append(
                TowerRow(
                    invoice_date=date,
                    invoice_number=raw.invoice_number,
                    item_code=line.item_code,
                    description=line.description,
                    quantity=supplied * retail_units,
                    cost_inc_gst=unit_cost(price, retail_units),
                    # Blank on purpose: the shop keeps its own sell prices in Tower. Campbells'
                    # REC.RET often differs from them (and is per case for cartons and cubes).
                    rrp=None,
                    barcode=line.barcode,
                    cost_ex_gst=unit_cost(price_ex_gst, retail_units),
                )
            )
        return rows
