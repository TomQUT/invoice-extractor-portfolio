"""Every validation check, pass and fail."""

from __future__ import annotations

import copy
import dataclasses
import datetime
from decimal import Decimal
from typing import Any

import pytest

from invoice_extractor.models import RawInvoice, Status
from invoice_extractor.pdf_text import extract_text
from invoice_extractor.pipeline import invoice_totals_for_csv
from invoice_extractor.profiles import get_profile
from invoice_extractor.profiles.distributors import DistributorsProfile
from invoice_extractor.rounding import balance_to_printed_total
from invoice_extractor.tower_csv import TowerRow
from invoice_extractor.validation import (
    CHECK_CSV_TOTALS,
    check_barcodes,
    check_csv_totals,
    check_duplicate_rows,
    check_invoice_type,
    check_line_notes,
    check_required_fields,
    check_totals,
    check_unit_prices,
    check_unshipped_lines,
    check_values_in_text,
    is_valid_gtin,
)
from tests.conftest import FAKE_PDF

PROFILE = DistributorsProfile()


@pytest.fixture(scope="module")
def fake_pdf_text() -> str:
    return extract_text(FAKE_PDF).joined()


def make_row(item_code: str = "01234", quantity: str = "24", cost: str = "1.65") -> TowerRow:
    return TowerRow(
        invoice_date=datetime.date(2026, 3, 5),
        invoice_number="9900123",
        item_code=item_code,
        description="TEST ITEM",
        quantity=Decimal(quantity),
        cost_inc_gst=Decimal(cost),
        rrp=None,
        barcode="",
    )


def modified(answer: dict[str, Any], **header: Any) -> RawInvoice:
    data = copy.deepcopy(answer)
    data.update(header)
    return RawInvoice.from_dict(data)


# 1. Totals ------------------------------------------------------------------------------------


def test_totals_pass_on_fixture(distributors_raw: RawInvoice) -> None:
    result = check_totals(distributors_raw, PROFILE)
    assert result.status is Status.PASS
    assert len(result.details) == 2  # both ex and inc GST compared


def test_totals_fail_when_a_line_is_missing(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["lines"].pop(0)
    result = check_totals(RawInvoice.from_dict(distributors_answer), PROFILE)
    assert result.status is Status.FAIL
    assert result.blocks_csv


def test_totals_allow_five_cents_of_rounding(distributors_answer: dict[str, Any]) -> None:
    result = check_totals(modified(distributors_answer, total_inc_gst="249.64"), PROFILE)
    assert result.status is Status.PASS


def test_totals_fail_just_over_tolerance(distributors_answer: dict[str, Any]) -> None:
    result = check_totals(modified(distributors_answer, total_inc_gst="249.65"), PROFILE)
    assert result.status is Status.FAIL


def test_totals_fail_when_no_printed_total(distributors_answer: dict[str, Any]) -> None:
    raw = modified(distributors_answer, total_inc_gst="", non_taxable_amount="", taxable_amount="")
    result = check_totals(raw, PROFILE)
    assert result.status is Status.FAIL
    assert "Could not find" in result.message


def test_totals_fail_on_unreadable_amount(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["lines"][0]["line_total_inc_gst"] = "abc"
    result = check_totals(RawInvoice.from_dict(distributors_answer), PROFILE)
    assert result.status is Status.FAIL


# Unit prices ----------------------------------------------------------------------------------


def test_unit_prices_pass_on_fixture(distributors_raw: RawInvoice) -> None:
    # Includes 1 x 26.214 vs a printed 26.21: supplier rounding within one cent.
    assert check_unit_prices(distributors_raw).status is Status.PASS


def test_misread_unit_price_fails(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["lines"][1]["unit_price_ex_gst"] = "5.900"  # really 9.500
    result = check_unit_prices(RawInvoice.from_dict(distributors_answer))
    assert result.status is Status.FAIL
    assert result.details[0].startswith("Line 2:")


def test_no_unit_prices_passes(distributors_answer: dict[str, Any]) -> None:
    for line in distributors_answer["lines"]:
        line["unit_price_ex_gst"] = ""
    result = check_unit_prices(RawInvoice.from_dict(distributors_answer))
    assert result.status is Status.PASS


def test_unit_price_must_be_on_the_items_pdf_line(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["lines"][0]["unit_price_ex_gst"] = "51.600"  # another line's price
    result = check_values_in_text(
        RawInvoice.from_dict(distributors_answer), extract_text(FAKE_PDF).joined()
    )
    assert result.status is Status.FAIL


# 2. Anti-hallucination --------------------------------------------------------------------------


def test_values_found_in_pdf(distributors_raw: RawInvoice, fake_pdf_text: str) -> None:
    assert check_values_in_text(distributors_raw, fake_pdf_text).status is Status.PASS


def test_invented_barcode_fails(distributors_answer: dict[str, Any], fake_pdf_text: str) -> None:
    distributors_answer["lines"][0]["barcode"] = "2000000000992"
    result = check_values_in_text(RawInvoice.from_dict(distributors_answer), fake_pdf_text)
    assert result.status is Status.FAIL
    assert "2000000000992" in result.details[0]


def test_reformatted_quantity_fails(
    distributors_answer: dict[str, Any], fake_pdf_text: str
) -> None:
    distributors_answer["lines"][1]["quantity"] = "2"  # LLM dropped the decimals
    result = check_values_in_text(RawInvoice.from_dict(distributors_answer), fake_pdf_text)
    assert result.status is Status.FAIL


def test_item_code_must_be_a_whole_word(distributors_answer: dict[str, Any]) -> None:
    # "123" is inside "01234" but is not itself in the text.
    distributors_answer["lines"] = [distributors_answer["lines"][0]]
    distributors_answer["lines"][0]["item_code"] = "123"
    text = "FAKE CHOC BAR 1.000 2000000000015 01234 3.00 OUTER 24"
    result = check_values_in_text(RawInvoice.from_dict(distributors_answer), text)
    assert result.status is Status.FAIL


def test_quantity_must_be_on_the_items_own_line(distributors_answer: dict[str, Any]) -> None:
    # "3.000" is in the PDF (another item's quantity) but not on the choc bar's line.
    distributors_answer["lines"][0]["quantity"] = "3.000"
    result = check_values_in_text(
        RawInvoice.from_dict(distributors_answer), extract_text(FAKE_PDF).joined()
    )
    assert result.status is Status.FAIL
    assert "quantity '3.000'" in result.details[0]


# 3. Barcodes ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "barcode",
    ["2000000000015", "20000011", "020000000084", "12000000000012", "96385074"],
)
def test_valid_gtins(barcode: str) -> None:
    assert is_valid_gtin(barcode)


@pytest.mark.parametrize("barcode", ["2000000000016", "20000012", "12345", "ABCDEFGH", ""])
def test_invalid_gtins(barcode: str) -> None:
    assert not is_valid_gtin(barcode)


def test_barcode_check_passes_on_fixture(distributors_raw: RawInvoice) -> None:
    assert check_barcodes(distributors_raw).status is Status.PASS


def test_bad_check_digit_warns(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["lines"][0]["barcode"] = "2000000000016"
    result = check_barcodes(RawInvoice.from_dict(distributors_answer))
    assert result.status is Status.WARN
    assert not result.blocks_csv


# 4. Required fields ---------------------------------------------------------------------------


def test_required_fields_pass(distributors_raw: RawInvoice) -> None:
    rows = PROFILE.to_tower_rows(distributors_raw)
    assert check_required_fields(distributors_raw, rows).status is Status.PASS


def test_required_fields_fail_without_invoice_number(distributors_answer: dict[str, Any]) -> None:
    raw = modified(distributors_answer, invoice_number="")
    result = check_required_fields(raw, [make_row()])
    assert result.status is Status.FAIL
    assert "Invoice number is missing" in result.details


def test_required_fields_fail_without_rows(distributors_raw: RawInvoice) -> None:
    result = check_required_fields(distributors_raw, [])
    assert result.status is Status.FAIL


def test_required_fields_fail_on_blank_description(distributors_raw: RawInvoice) -> None:
    blank = TowerRow(
        invoice_date=datetime.date(2026, 3, 5),
        invoice_number="1",
        item_code="1",
        description="",
        quantity=Decimal(1),
        cost_inc_gst=Decimal(1),
        rrp=None,
        barcode="",
    )
    assert check_required_fields(distributors_raw, [blank]).status is Status.FAIL


# 5. Duplicates --------------------------------------------------------------------------------


def test_no_duplicates() -> None:
    rows = [make_row("1"), make_row("2"), make_row("1")]  # same code but not adjacent
    assert check_duplicate_rows(rows).status is Status.PASS


def test_adjacent_duplicate_warns() -> None:
    result = check_duplicate_rows([make_row("1"), make_row("1"), make_row("2")])
    assert result.status is Status.WARN
    assert "Rows 1 and 2" in result.details[0]


def test_same_code_different_quantity_is_not_a_duplicate() -> None:
    rows = [make_row("1", quantity="24"), make_row("1", quantity="12")]
    assert check_duplicate_rows(rows).status is Status.PASS


# 6. Invoice type ------------------------------------------------------------------------------


def test_type_matches(fake_pdf_text: str) -> None:
    assert check_invoice_type(PROFILE, fake_pdf_text).status is Status.PASS


def test_type_mismatch_warns() -> None:
    result = check_invoice_type(PROFILE, "Acme Wholesale Pty Ltd  Tax Invoice")
    assert result.status is Status.WARN
    assert "does not look like" in result.message


# Extra information ----------------------------------------------------------------------------


def test_notes_are_reported(distributors_raw: RawInvoice) -> None:
    result = check_line_notes(distributors_raw)
    assert result.status is Status.WARN
    assert "PRICE RISE" in result.details[0]


def test_no_notes_passes(distributors_answer: dict[str, Any]) -> None:
    for line in distributors_answer["lines"]:
        line["note"] = ""
    assert check_line_notes(RawInvoice.from_dict(distributors_answer)).status is Status.PASS


def test_unshipped_lines_are_listed(distributors_raw: RawInvoice) -> None:
    result = check_unshipped_lines(distributors_raw)
    assert result.status is Status.WARN
    assert "07777" in result.details[0]


def test_all_shipped_passes(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["lines"].pop(4)
    assert check_unshipped_lines(RawInvoice.from_dict(distributors_answer)).status is Status.PASS


def test_csv_totals_fail_when_a_unit_cost_is_wrong(distributors_raw) -> None:
    """A wrong pack size or unit cost shows up as the CSV not adding up, for any supplier."""
    profile = get_profile("distributors")
    rows, _ = balance_to_printed_total(
        profile.to_tower_rows(distributors_raw), invoice_totals_for_csv(distributors_raw, profile)
    )
    assert check_csv_totals(distributors_raw, rows, profile).status is Status.PASS

    first = rows[0]
    rows[0] = dataclasses.replace(
        first, cost_inc_gst=first.cost_inc_gst * 2, cost_ex_gst=first.cost_ex_gst * 2
    )
    result = check_csv_totals(distributors_raw, rows, profile)
    assert result.name == CHECK_CSV_TOTALS
    assert result.status is Status.FAIL
    assert "CSV adds up" in result.details[0]


def test_csv_totals_fail_when_a_line_has_no_cost_ex_gst(distributors_raw) -> None:
    profile = get_profile("distributors")
    rows = profile.to_tower_rows(distributors_raw)
    rows[0] = dataclasses.replace(rows[0], cost_ex_gst=None)
    result = check_csv_totals(distributors_raw, rows, profile)
    assert result.status is Status.FAIL
    assert "no cost ex GST" in result.message
