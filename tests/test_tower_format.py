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

from invoice_extractor.models import COMMON_HEADER_KEYS, COMMON_LINE_KEYS, RawInvoice
from invoice_extractor.pipeline import convert, write_result_csv
from invoice_extractor.profiles import PROFILES, get_profile
from invoice_extractor.tower_csv import (
    TOWER_COLUMNS,
    TowerRow,
    format_cost,
    format_money,
    format_quantity,
    tower_csv_bytes,
)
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
)
EXPECTED_HEADER_LINE = (
    b"Invoice Date,Invoice Number,Item Code,Description,Quantity,Cost Inc GST,RRP,Barcode\r\n"
)
UTF8_BOM = b"\xef\xbb\xbf"
DATE_PATTERN = re.compile(r"^\d{2}/\d{2}/\d{4}$")
MONEY_PATTERN = re.compile(r"^-?\d+\.\d{2}$")
COST_PATTERN = re.compile(r"^-?\d+\.\d{4}$")
QUANTITY_PATTERN = re.compile(r"^-?\d+(\.\d+)?$")


# Golden file ----------------------------------------------------------------------------------


def test_golden_file_byte_for_byte(tmp_path) -> None:
    reader = FakeReader(load_llm_fixture("distributors"))
    result = convert(FAKE_PDF, get_profile("distributors"), reader)
    output_path = write_result_csv(result, tmp_path)

    assert output_path.name == "9900123.csv"
    assert output_path.read_bytes() == GOLDEN_CSV.read_bytes()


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
    assert len(field_names) == len(TOWER_COLUMNS)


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
    assert tower_csv_bytes([row]).endswith(b",020000000084\r\n")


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
        invoice_date, invoice_number, item_code, description, quantity, cost, rrp, _barcode = record
        assert DATE_PATTERN.match(invoice_date), f"bad date {invoice_date!r}"
        assert invoice_number, "missing invoice number"
        assert item_code, "missing item code"
        assert description, "missing description"
        assert QUANTITY_PATTERN.match(quantity), f"bad quantity {quantity!r}"
        assert COST_PATTERN.match(cost), f"cost not 4 dp: {cost!r}"
        assert rrp == "" or MONEY_PATTERN.match(rrp), f"RRP not 2 dp: {rrp!r}"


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
