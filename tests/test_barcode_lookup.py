"""Barcode lookups for suppliers whose invoices print no barcodes."""

from __future__ import annotations

import dataclasses
import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from invoice_extractor.barcode_lookup import (
    LookupEntry,
    apply_lookup,
    load_barcode_lookup,
    lookup_path,
)
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.models import RawInvoice, Status
from invoice_extractor.profiles import get_profile
from invoice_extractor.tower_csv import TowerRow
from invoice_extractor.validation import check_barcodes, check_barcodes_present

HEADER = "Supplier Code,Barcode,Description,Note\n"


def make_row(item_code: str, barcode: str = "") -> TowerRow:
    return TowerRow(
        invoice_date=datetime.date(2026, 3, 5),
        invoice_number="1",
        item_code=item_code,
        description=f"ITEM {item_code}",
        quantity=Decimal(24),
        cost_inc_gst=Decimal("1.25"),
        rrp=None,
        barcode=barcode,
    )


def write_lookup(folder: Path, text: str, encoding: str = "utf-8") -> Path:
    path = folder / "coke_barcodes.csv"
    path.write_text(text, encoding=encoding)
    return path


def test_lookup_path_uses_profile_id_and_configured_folder(isolated_lookup_dir: Path) -> None:
    assert lookup_path("coke") == isolated_lookup_dir / "coke_barcodes.csv"


def test_missing_file_gives_empty_lookup(tmp_path: Path) -> None:
    assert load_barcode_lookup(tmp_path / "nope.csv") == {}


def test_reads_codes_and_skips_blank_barcodes(tmp_path: Path) -> None:
    path = write_lookup(tmp_path, HEADER + "001201,2000000000015,COLA,\n001202,,WATER,scan it\n")
    assert load_barcode_lookup(path) == {"001201": LookupEntry("2000000000015")}


def test_accepts_a_file_saved_with_a_bom(tmp_path: Path) -> None:
    path = write_lookup(tmp_path, HEADER + "001201,2000000000015,COLA,\n", encoding="utf-8-sig")
    assert load_barcode_lookup(path) == {"001201": LookupEntry("2000000000015")}


def test_missing_columns_raise_readable_error(tmp_path: Path) -> None:
    path = write_lookup(tmp_path, "Code,EAN\n001201,2000000000015\n")
    with pytest.raises(ValidationFailed, match="needs the columns"):
        load_barcode_lookup(path)


def test_conflicting_duplicate_raises(tmp_path: Path) -> None:
    text = HEADER + "001201,2000000000015,A,\n001201,2000000000022,B,\n"
    with pytest.raises(ValidationFailed, match="twice"):
        load_barcode_lookup(write_lookup(tmp_path, text))


def test_fill_only_blank_barcodes() -> None:
    rows = [make_row("001201"), make_row("001202", barcode="2000000000039"), make_row("009999")]
    lookup = {"001201": LookupEntry("2000000000015"), "001202": LookupEntry("2000000000022")}
    filled = apply_lookup(rows, lookup)
    assert [row.barcode for row in filled] == ["2000000000015", "2000000000039", ""]


def test_barcodes_present_not_needed_for_distributors() -> None:
    result = check_barcodes_present([make_row("1")], get_profile("distributors"))
    assert result.status is Status.PASS


def test_barcodes_present_fails_for_coke_rows_without_barcode() -> None:
    rows = [make_row("001201", "2000000000015"), make_row("001202")]
    result = check_barcodes_present(rows, get_profile("coke"))
    assert result.status is Status.FAIL
    assert result.details == ("001202  ITEM 001202",)


def test_barcodes_present_passes_when_all_filled() -> None:
    result = check_barcodes_present([make_row("001201", "2000000000015")], get_profile("coke"))
    assert result.status is Status.PASS


def test_typo_in_lookup_barcode_is_flagged() -> None:
    raw = RawInvoice.from_dict({"lines": []})
    result = check_barcodes(raw, [make_row("001201", "2000000000016")])
    assert result.status is Status.WARN
    assert "2000000000016" in result.details[0]


SPLIT_HEADER = "Supplier Code,Barcode,Split Into,Description\n"


def make_carton_row() -> TowerRow:
    """A cigarette carton as the Campbells profile produces it: 1 unit at the carton price."""
    return TowerRow(
        invoice_date=datetime.date(2026, 3, 5),
        invoice_number="1",
        item_code="009100",
        description="FAKE SMOKES 200X20",
        quantity=Decimal(1),
        cost_inc_gst=Decimal("367.28"),
        rrp=Decimal("447.69"),
        barcode="",
    )


def test_reads_split_into(tmp_path: Path) -> None:
    text = SPLIT_HEADER + "009100,2000000000015,10,CARTON\n009101,2000000000022,,SINGLE\n"
    lookup = load_barcode_lookup(write_lookup(tmp_path, text))
    assert lookup["009100"] == LookupEntry("2000000000015", 10)
    assert lookup["009101"] == LookupEntry("2000000000022", None)


def test_split_without_barcode_is_kept(tmp_path: Path) -> None:
    lookup = load_barcode_lookup(write_lookup(tmp_path, SPLIT_HEADER + "009100,,10,CARTON\n"))
    assert lookup == {"009100": LookupEntry("", 10)}


@pytest.mark.parametrize("bad_value", ["2.5", "0", "-3", "ten"])
def test_bad_split_into_raises(tmp_path: Path, bad_value: str) -> None:
    path = write_lookup(tmp_path, SPLIT_HEADER + f"009100,2000000000015,{bad_value},CARTON\n")
    with pytest.raises(ValidationFailed, match="Split Into"):
        load_barcode_lookup(path)


def test_split_turns_a_carton_into_packs() -> None:
    lookup = {"009100": LookupEntry("2000000000015", 10)}
    (row,) = apply_lookup([make_carton_row()], lookup)
    assert row.quantity == Decimal(10)
    assert row.cost_inc_gst == Decimal("36.728")
    assert row.rrp == Decimal("44.769")
    assert row.barcode == "2000000000015"


def test_split_keeps_credits_negative() -> None:
    credit = dataclasses.replace(make_carton_row(), quantity=Decimal(-2))
    (row,) = apply_lookup([credit], {"009100": LookupEntry("", 10)})
    assert row.quantity == Decimal(-20)


@pytest.mark.parametrize("mangled", ["9.30068E+12", "9.300675E+12", "9300675079655.0"])
def test_barcode_mangled_by_excel_gives_a_clear_error(tmp_path: Path, mangled: str) -> None:
    path = write_lookup(tmp_path, HEADER + f"001201,{mangled},COLA,\n")
    with pytest.raises(ValidationFailed, match="Excel"):
        load_barcode_lookup(path)


def test_barcode_with_letters_is_refused(tmp_path: Path) -> None:
    path = write_lookup(tmp_path, HEADER + "001201,93OO675079655,COLA,\n")
    with pytest.raises(ValidationFailed, match="digits only"):
        load_barcode_lookup(path)


def test_codes_match_even_when_excel_dropped_the_leading_zeros() -> None:
    rows = [make_row("001331"), make_row("070932")]
    filled = apply_lookup(
        rows, {"1331": LookupEntry("9310072001210"), "0070932": LookupEntry("9334714000096")}
    )
    assert [row.barcode for row in filled] == ["9310072001210", "9334714000096"]
