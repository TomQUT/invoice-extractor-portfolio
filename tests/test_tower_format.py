"""The frozen Tower CSV format: golden file, frozen definitions, and a contract over PROFILES.

If one of these tests fails, do NOT update the expected values to make it pass. Every Tower
import template depends on this format.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime
import io
import re
from decimal import Decimal

import pytest

from invoice_extractor.barcode_lookup import LookupEntry
from invoice_extractor.models import (
    COMMON_HEADER_KEYS,
    COMMON_LINE_KEYS,
    ConversionResult,
    RawInvoice,
    Status,
)
from invoice_extractor.pipeline import convert, convert_text
from invoice_extractor.profiles import PROFILES, get_profile
from invoice_extractor.tower_csv import (
    TOWER_COLUMNS,
    InvoiceTotals,
    TowerRow,
    format_cost,
    format_money,
    format_quantity,
    tower_csv_bytes,
)
from invoice_extractor.validation import CHECK_CSV_TOTALS
from tests.conftest import (
    FAKE_PDF,
    FIXTURES_DIR,
    GOLDEN_CSV,
    FakeReader,
    llm_fixture_path,
    load_llm_fixture,
)

EXPECTED_COLUMNS = (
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
EXPECTED_ROW_FIELDS = (
    "invoice_date",
    "invoice_number",
    "item_code",
    "description",
    "quantity",
    "cost_inc_gst",
    "rrp",
    "barcode",
    "cost_ex_gst",
)
EXPECTED_HEADER_LINE = (
    b"Invoice Date,Invoice Number,Item Code,Description,Quantity,Cost Inc GST,RRP,Barcode,"
    b"Cost Ex GST,Freight Inc GST,Total GST,Total Inc GST\r\n"
)
UTF8_BOM = b"\xef\xbb\xbf"
DATE_PATTERN = re.compile(r"^\d{2}/\d{2}/\d{4}$")
MONEY_PATTERN = re.compile(r"^-?\d+\.\d{2}$")
COST_PATTERN = re.compile(r"^-?\d+\.\d{4}$")
QUANTITY_PATTERN = re.compile(r"^-?\d+(\.\d+)?$")


# Golden file ----------------------------------------------------------------------------------


def test_golden_file_byte_for_byte() -> None:
    reader = FakeReader(load_llm_fixture("distributors"))
    result = convert(FAKE_PDF, get_profile("distributors"), reader)
    assert result.csv_filename == "9900123.csv"
    assert result.csv_bytes == GOLDEN_CSV.read_bytes()


def test_golden_file_itself_is_well_formed() -> None:
    content = GOLDEN_CSV.read_bytes()
    assert content.startswith(EXPECTED_HEADER_LINE)
    assert not content.startswith(UTF8_BOM)


# Frozen definitions ---------------------------------------------------------------------------


def test_tower_columns_are_frozen() -> None:
    assert isinstance(TOWER_COLUMNS, tuple)
    assert TOWER_COLUMNS == EXPECTED_COLUMNS


def test_tower_row_fields_are_frozen() -> None:
    field_names = tuple(field.name for field in dataclasses.fields(TowerRow))
    assert field_names == EXPECTED_ROW_FIELDS
    assert len(field_names) + 3 == len(TOWER_COLUMNS)  # + freight, total GST, total


def test_tower_row_is_immutable() -> None:
    row = TowerRow(datetime.date(2026, 1, 1), "1", "1", "x", Decimal(1), Decimal(1), None, "")
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.quantity = Decimal(2)  # type: ignore[misc]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("2.0475", "2.05"), ("2.365", "2.37"), ("2.4025", "2.40"), ("10", "10.00"), ("0.005", "0.01")],
)
def test_rrp_money_rounds_half_up_to_two_places(value: str, expected: str) -> None:
    assert format_money(Decimal(value)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("3.430166", "3.4302"), ("2.40295", "2.4030"), ("3.575", "3.5750"), ("2.5", "2.5000")],
)
def test_cost_rounds_half_up_to_four_places(value: str, expected: str) -> None:
    assert format_cost(Decimal(value)) == expected


@pytest.mark.parametrize(
    ("value", "expected"), [("24", "24"), ("24.000", "24"), ("-3", "-3"), ("1.500", "1.5")]
)
def test_quantity_format(value: str, expected: str) -> None:
    assert format_quantity(Decimal(value)) == expected


def test_barcode_is_never_reformatted() -> None:
    row = TowerRow(
        datetime.date(2026, 1, 1), "1", "007", "x", Decimal(1), Decimal(1), None, "020000000084"
    )
    assert b",007," in tower_csv_bytes([row])
    assert b",020000000084," in tower_csv_bytes([row])


def test_lines_plus_freight_add_up_the_way_tower_adds_them() -> None:
    """Tower: quantity x Cost Price, plus Freight as given = Invoice Total (Inc. GST)."""
    reader = FakeReader(load_llm_fixture("distributors"))
    result = convert(FAKE_PDF, get_profile("distributors"), reader)
    records = list(csv.reader(io.StringIO(result.csv_bytes.decode("utf-8"), newline="")))[1:]
    lines_inc = sum(Decimal(record[4]) * Decimal(record[5]) for record in records)
    freight, gst, total = (Decimal(value) for value in records[0][9:12])
    assert freight == Decimal("9.90")  # the handling fee including GST
    assert (gst, total) == (Decimal("21.38"), Decimal("249.59"))
    assert abs(lines_inc + freight - total) <= Decimal("0.05")
    assert all(record[9:12] == records[0][9:12] for record in records)


def test_totals_are_blank_when_unknown_and_freight_defaults_to_zero() -> None:
    row = TowerRow(datetime.date(2026, 1, 1), "1", "1", "x", Decimal(1), Decimal(1), None, "")
    assert tower_csv_bytes([row]).endswith(b",,,,\r\n")
    totals = InvoiceTotals(
        freight_inc_gst=Decimal(0), gst=Decimal("1.5"), total_inc_gst=Decimal(15)
    )
    assert tower_csv_bytes([row], totals).endswith(b",0.00,1.50,15.00\r\n")


# Contract over every registered profile -------------------------------------------------------


def assert_tower_format(content: bytes) -> None:
    """The format checks every profile's output must pass."""
    assert not content.startswith(UTF8_BOM), "CSV must not start with a BOM"
    assert content.startswith(EXPECTED_HEADER_LINE), "header line changed"
    text = content.decode("utf-8")
    records = list(csv.reader(io.StringIO(text, newline="")))
    assert tuple(records[0]) == EXPECTED_COLUMNS
    assert len(records) > 1, "no data rows"

    for record in records[1:]:
        assert len(record) == len(EXPECTED_COLUMNS), f"wrong column count: {record}"
        invoice_date, invoice_number, item_code, description, quantity, cost, rrp = record[:7]
        cost_ex_gst = record[8]
        assert DATE_PATTERN.match(invoice_date), f"bad date {invoice_date!r}"
        assert invoice_number, "missing invoice number"
        assert item_code, "missing item code"
        assert description, "missing description"
        assert QUANTITY_PATTERN.match(quantity), f"bad quantity {quantity!r}"
        assert COST_PATTERN.match(cost), f"cost not 4 dp: {cost!r}"
        assert rrp == "" or MONEY_PATTERN.match(rrp), f"RRP not 2 dp: {rrp!r}"
        assert COST_PATTERN.match(cost_ex_gst), f"cost ex GST not 4 dp: {cost_ex_gst!r}"
        assert Decimal(cost_ex_gst) <= Decimal(cost), "cost ex GST above cost inc GST"
        for total in record[9:12]:
            assert total == "" or MONEY_PATTERN.match(total), f"total not 2 dp: {total!r}"


@pytest.mark.parametrize("profile_id", sorted(PROFILES))
def test_every_profile_ships_a_fixture(profile_id: str) -> None:
    profile = PROFILES[profile_id]
    fixture = (
        FIXTURES_DIR / f"fake_{profile_id}_text.txt"
        if profile.local_reader is not None
        else llm_fixture_path(profile_id)
    )
    assert fixture.exists(), f"Add {fixture.name} with invented data for the contract test."


@pytest.mark.parametrize(
    "profile_id", sorted(key for key, profile in PROFILES.items() if profile.local_reader is None)
)
def test_every_profile_schema_has_the_common_keys(profile_id: str) -> None:
    schema = PROFILES[profile_id].json_schema
    for key in COMMON_HEADER_KEYS:
        assert key in schema, f"{profile_id} schema is missing '{key}'"
    for key in COMMON_LINE_KEYS:
        assert key in schema["lines"][0], f"{profile_id} line schema is missing '{key}'"


@pytest.mark.parametrize("profile_id", sorted(PROFILES))
def test_every_profile_output_passes_the_format_checks(profile_id: str) -> None:
    profile = PROFILES[profile_id]
    if profile.local_reader is None:
        raw = RawInvoice.from_dict(load_llm_fixture(profile_id))
    else:
        text = (FIXTURES_DIR / f"fake_{profile_id}_text.txt").read_text(encoding="utf-8")
        raw = profile.local_reader.extract(text, profile)
    rows = profile.to_tower_rows(raw)
    for row in rows:
        assert isinstance(row, TowerRow), "profiles must return TowerRow objects only"
    assert_tower_format(tower_csv_bytes(rows))


def convert_profile_fixture(profile_id: str) -> ConversionResult:
    """Run one profile's invented invoice through the whole pipeline, as the web app does."""
    profile = PROFILES[profile_id]
    if profile.local_reader is None:
        return convert(FAKE_PDF, profile, FakeReader(load_llm_fixture(profile_id)))
    text = (FIXTURES_DIR / f"fake_{profile_id}_text.txt").read_text(encoding="utf-8")
    raw = profile.local_reader.extract(text, profile)
    # Give every item a barcode, so only the money is being tested here.
    lookup = {line.item_code: LookupEntry("2000000000015") for line in raw.lines}
    return convert_text(text, profile, profile.local_reader, lookup=lookup)


@pytest.mark.parametrize("profile_id", sorted(PROFILES))
def test_every_profile_csv_adds_up_to_the_invoice(profile_id: str) -> None:
    """One rule for every supplier: what Tower reads from the CSV equals the printed totals."""
    result = convert_profile_fixture(profile_id)
    check = next(check for check in result.checks if check.name == CHECK_CSV_TOTALS)
    assert check.status is Status.PASS, check.details
    assert not result.has_blocking_failure, result.failed_checks

    records = list(csv.reader(io.StringIO(result.csv_bytes.decode("utf-8"), newline="")))
    assert tuple(records[0]) == EXPECTED_COLUMNS
    for record in records[1:]:
        assert record[8], "every line needs Cost Ex GST"
        assert all(record[9:12]), "every line needs freight, total GST and the invoice total"
