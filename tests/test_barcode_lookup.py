"""Barcode lookups for suppliers whose invoices print no barcodes."""

from __future__ import annotations

import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from invoice_extractor.barcode_lookup import (
    fill_missing_barcodes,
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
    assert load_barcode_lookup(path) == {"001201": "2000000000015"}


def test_accepts_a_file_saved_with_a_bom(tmp_path: Path) -> None:
    path = write_lookup(tmp_path, HEADER + "001201,2000000000015,COLA,\n", encoding="utf-8-sig")
    assert load_barcode_lookup(path) == {"001201": "2000000000015"}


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
    lookup = {"001201": "2000000000015", "001202": "2000000000022"}
    filled = fill_missing_barcodes(rows, lookup)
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
