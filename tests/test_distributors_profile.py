"""DistributorsProfile: GST, unit cost, credits, dates, skipped lines, looks_like."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import pytest

from invoice_extractor.errors import ValidationFailed
from invoice_extractor.models import RawInvoice
from invoice_extractor.profiles.distributors import DistributorsProfile

PROFILE = DistributorsProfile()


def make_line(**overrides: str) -> dict[str, str]:
    """One OUTER line of 24, $36.00 ex / $39.60 inc, with overrides."""
    line = {
        "description": "TEST ITEM",
        "quantity": "1.000",
        "barcode": "2000000000015",
        "item_code": "01234",
        "rrp": "3.00",
        "sold_as": "OUTER",
        "units_per_outer": "24",
        "gst_rate": "10.00",
        "line_total_ex_gst": "36.00",
        "line_total_inc_gst": "39.60",
        "note": "",
    }
    line.update(overrides)
    return line


def make_invoice(lines: list[dict[str, str]], **header: Any) -> RawInvoice:
    data: dict[str, Any] = {
        "document_type": "Tax Invoice",
        "invoice_number": "9900123",
        "invoice_date": "5 Mar 2026",
        "total_ex_gst": "",
        "total_inc_gst": "",
        "lines": lines,
    }
    data.update(header)
    return RawInvoice.from_dict(data)


def only_row(invoice: RawInvoice):
    rows = PROFILE.to_tower_rows(invoice)
    assert len(rows) == 1
    return rows[0]


def test_outer_is_converted_to_retail_units_and_unit_cost() -> None:
    row = only_row(make_invoice([make_line()]))
    assert row.quantity == Decimal("24")
    assert row.cost_inc_gst == Decimal("1.65")  # 39.60 / 24


def test_cost_uses_unit_price_plus_gst_per_retail_unit() -> None:
    # 37.420 x 1.10 / 12 = 3.430166..., more precise than the cent-rounded 41.16 / 12 = 3.43
    line = make_line(
        unit_price_ex_gst="37.420",
        units_per_outer="12",
        line_total_ex_gst="37.42",
        line_total_inc_gst="41.16",
    )
    row = only_row(make_invoice([line]))
    assert row.quantity == Decimal("12")
    assert row.cost_inc_gst == Decimal("37.420") * Decimal("1.10") / Decimal("12")


def test_unit_price_cost_for_unit_and_gst_free_lines() -> None:
    unit_line = make_line(sold_as="UNIT", quantity="3.000", unit_price_ex_gst="3.250")
    gst_free = make_line(item_code="05001", unit_price_ex_gst="2.500", gst_rate="0.00")
    rows = PROFILE.to_tower_rows(make_invoice([unit_line, gst_free]))
    assert rows[0].quantity == Decimal("3")
    assert rows[0].cost_inc_gst == Decimal("3.5750")  # 3.250 x 1.10
    assert rows[1].cost_inc_gst == Decimal("2.500") / Decimal("24")


def test_credit_with_unit_price_keeps_cost_positive() -> None:
    line = make_line(
        quantity="-1.000",
        unit_price_ex_gst="-36.000",
        line_total_ex_gst="-36.00",
        line_total_inc_gst="-39.60",
    )
    row = only_row(make_invoice([line]))
    assert row.quantity == Decimal("-24")
    assert row.cost_inc_gst == Decimal("1.65")


def test_unit_lines_keep_the_shipped_quantity() -> None:
    line = make_line(sold_as="UNIT", quantity="2.000", line_total_inc_gst="20.90")
    row = only_row(make_invoice([line]))
    assert row.quantity == Decimal("2")
    assert row.cost_inc_gst == Decimal("10.45")


# Without a unit price the profile falls back to line total / quantity.
def test_ex_gst_is_converted_to_inc_gst_when_inc_is_not_printed() -> None:
    line = make_line(line_total_inc_gst="", line_total_ex_gst="36.00", gst_rate="10.00")
    row = only_row(make_invoice([line]))
    assert row.cost_inc_gst == Decimal("1.65")  # 36.00 * 1.10 / 24


def test_gst_free_line_without_inc_total_keeps_ex_amount() -> None:
    line = make_line(line_total_inc_gst="", line_total_ex_gst="14.40", gst_rate="0.00")
    row = only_row(make_invoice([line]))
    assert row.cost_inc_gst == Decimal("0.60")


def test_unit_cost_is_not_rounded_by_the_profile() -> None:
    # Rounding belongs to tower_csv.py, so the profile keeps full precision.
    row = only_row(make_invoice([make_line(line_total_inc_gst="56.76")]))
    assert row.cost_inc_gst == Decimal("2.365")


def test_date_is_parsed_to_a_date_object() -> None:
    row = only_row(make_invoice([make_line()], invoice_date="2 Sep 2026"))
    assert row.invoice_date == datetime.date(2026, 9, 2)


def test_unreadable_date_raises() -> None:
    with pytest.raises(ValidationFailed, match="invoice date"):
        PROFILE.to_tower_rows(make_invoice([make_line()], invoice_date="next Tuesday"))


def test_missing_invoice_number_raises() -> None:
    with pytest.raises(ValidationFailed, match="invoice number"):
        PROFILE.to_tower_rows(make_invoice([make_line()], invoice_number=""))


def test_negative_quantity_line_is_a_credit() -> None:
    line = make_line(quantity="-1.000", line_total_ex_gst="-36.00", line_total_inc_gst="-39.60")
    row = only_row(make_invoice([line]))
    assert row.quantity == Decimal("-24")
    assert row.cost_inc_gst == Decimal("1.65")  # cost stays positive


def test_trailing_minus_is_a_credit() -> None:
    row = only_row(make_invoice([make_line(quantity="1.000-")]))
    assert row.quantity == Decimal("-24")


def test_credit_note_document_makes_every_line_negative() -> None:
    invoice = make_invoice([make_line(), make_line(item_code="05001")], document_type="Credit Note")
    rows = PROFILE.to_tower_rows(invoice)
    assert [row.quantity for row in rows] == [Decimal("-24"), Decimal("-24")]


def test_zero_quantity_lines_are_left_out() -> None:
    shipped = make_line()
    not_shipped = make_line(item_code="07777", quantity="0.000", line_total_inc_gst="0.00")
    rows = PROFILE.to_tower_rows(make_invoice([shipped, not_shipped]))
    assert [row.item_code for row in rows] == ["01234"]


def test_zero_or_status_rrp_becomes_none() -> None:
    assert only_row(make_invoice([make_line(rrp="0.00")])).rrp is None
    assert only_row(make_invoice([make_line(rrp="OUT OF STOCK")])).rrp is None
    assert only_row(make_invoice([make_line(rrp="3.00")])).rrp == Decimal("3.00")


def test_codes_and_barcodes_are_kept_as_text() -> None:
    row = only_row(make_invoice([make_line(item_code="00012", barcode="020000000084")]))
    assert row.item_code == "00012"
    assert row.barcode == "020000000084"


def test_outer_without_units_per_outer_raises() -> None:
    with pytest.raises(ValidationFailed, match="units per outer"):
        PROFILE.to_tower_rows(make_invoice([make_line(units_per_outer="")]))


def test_bad_quantity_raises_readable_error() -> None:
    with pytest.raises(ValidationFailed, match="quantity for item 01234"):
        PROFILE.to_tower_rows(make_invoice([make_line(quantity="lots")]))


def test_printed_total_ex_gst_adds_taxable_parts(distributors_raw: RawInvoice) -> None:
    assert PROFILE.printed_total_ex_gst(distributors_raw) == Decimal("228.21")
    assert PROFILE.printed_total_inc_gst(distributors_raw) == Decimal("249.59")


def test_full_fixture_converts(distributors_raw: RawInvoice) -> None:
    rows = PROFILE.to_tower_rows(distributors_raw)
    assert len(rows) == 8  # 9 lines, one not shipped
    assert rows[4].description == "FAKE TRAVEL PACK TOOTHBRUSH PASTE & FLOSS 20ML"


def test_looks_like_handles_letter_spacing() -> None:
    assert PROFILE.looks_like("T h e  D i s t r i b u t o r s  B r i s b a n e  Pty Ltd")
    assert PROFILE.looks_like("Email: orders@distbris.com.au")
    assert not PROFILE.looks_like("Some Other Wholesaler Pty Ltd  Tax Invoice")
