"""SQLite barcode store: first-run copy from CSV, validation, leading zeros, duplicates."""

from __future__ import annotations

from pathlib import Path

import pytest

from invoice_extractor.barcode_lookup import LookupEntry
from invoice_extractor.errors import ValidationFailed
from web.barcode_store import BarcodeStore

CSV_TEXT = (
    "Supplier Code,Barcode,Split Into,Description,Tower Item,Note\n"
    "001201,2000000000015,,FAKE COLA,COLA 600ML,\n"
    "009100,2000000000022,10,FAKE SMOKES 200X20,,carton\n"
    "009101,,,FAKE WATER,,scan it\n"
)


@pytest.fixture
def store(tmp_path: Path) -> BarcodeStore:
    return BarcodeStore(tmp_path / "invoices.db")


def write_csv(folder: Path, text: str = CSV_TEXT) -> Path:
    path = folder / "coke_barcodes.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_seed_copies_the_csv_once(store: BarcodeStore, tmp_path: Path) -> None:
    path = write_csv(tmp_path)
    assert store.seed_from_csv("coke", path) == 3
    assert store.lookup("coke") == {
        "001201": LookupEntry("2000000000015"),
        "009100": LookupEntry("2000000000022", 10),
        "009101": LookupEntry(""),
    }
    entry = store.get("coke", "001201")
    assert entry is not None and entry.tower_item == "COLA 600ML"

    # Later edits to the CSV are ignored: the database is the list that counts now.
    write_csv(tmp_path, CSV_TEXT.replace("2000000000015", "2000000000039"))
    assert store.seed_from_csv("coke", path) is None
    assert store.lookup("coke")["001201"].barcode == "2000000000015"


def test_seed_waits_for_a_file_and_skips_a_broken_one(store: BarcodeStore, tmp_path: Path) -> None:
    path = tmp_path / "coke_barcodes.csv"
    assert store.seed_from_csv("coke", path) is None
    assert not store.is_seeded("coke")

    path.write_text("Supplier Code,Barcode\n001201,9.30068E+12\n", encoding="utf-8")
    with pytest.raises(ValidationFailed, match="Excel"):
        store.seed_from_csv("coke", path)
    assert not store.is_seeded("coke")

    write_csv(tmp_path)
    assert store.seed_from_csv("coke", path) == 3


def test_suppliers_are_kept_apart(store: BarcodeStore) -> None:
    store.save("coke", "001201", "2000000000015")
    assert store.lookup("campbells") == {}


def test_save_add_change_and_delete(store: BarcodeStore) -> None:
    store.save("campbells", "308953", "9310072000282", description="TIM TAM 200GM")
    store.save("campbells", "308953", "9310072001210", description="TIM TAM 200GM")
    assert store.lookup("campbells") == {"308953": LookupEntry("9310072001210")}
    assert store.delete("campbells", "308953") is True
    assert store.delete("campbells", "308953") is False
    assert store.entries("campbells") == []


def test_leading_zeros_are_the_same_product(store: BarcodeStore) -> None:
    store.save("campbells", "001331", "9310072001210", description="TIM TAM CHEWY")
    store.save("campbells", "1331", "9310072000282")
    entries = store.entries("campbells")
    assert len(entries) == 1
    assert entries[0].barcode == "9310072000282"
    assert store.get("campbells", "01331") is not None


@pytest.mark.parametrize(
    ("barcode", "reason"),
    [
        ("93100720O0282", "digits only"),
        ("12345", "8, 12 or 13 digits"),
        ("19310072000289", "carton"),
        ("9310072000283", "check digit"),
    ],
)
def test_bad_barcodes_are_refused(store: BarcodeStore, barcode: str, reason: str) -> None:
    with pytest.raises(ValidationFailed, match=reason):
        store.save("campbells", "308953", barcode)
    assert store.entries("campbells") == []


def test_spaces_in_a_typed_barcode_are_ignored(store: BarcodeStore) -> None:
    entry = store.save("campbells", "308953", " 9310072 000282 ")
    assert entry.barcode == "9310072000282"


def test_same_barcode_on_two_products_is_refused(store: BarcodeStore) -> None:
    store.save("campbells", "136770", "9310052310394", description="M/LAND XTRA TSTY")
    with pytest.raises(ValidationFailed, match="already saved for 136770"):
        store.save("campbells", "937684", "9310052310394")


@pytest.mark.parametrize("bad_split", ["ten", "0", "-2"])
def test_bad_split_into_is_refused(store: BarcodeStore, bad_split: str) -> None:
    with pytest.raises(ValidationFailed, match="Split into"):
        store.save("campbells", "158549", "9327329016668", split_into=bad_split)


def test_split_into_of_one_means_no_split(store: BarcodeStore) -> None:
    assert store.save("campbells", "1", "9310072000282", split_into="1").split_into is None


def test_bad_supplier_code_is_refused(store: BarcodeStore) -> None:
    with pytest.raises(ValidationFailed, match="item code"):
        store.save("campbells", "  ", "9310072000282")


def test_quick_add_keeps_existing_details(store: BarcodeStore) -> None:
    store.save(
        "campbells",
        "158549",
        "",
        split_into=10,
        description="LAMB&BUTLR REGULAR 200X20",
        note="single pack",
    )
    entry = store.save("campbells", "158549", "9327329016668", keep_existing_details=True)
    assert entry.split_into == 10
    assert entry.description == "LAMB&BUTLR REGULAR 200X20"
    assert entry.note == "single pack"
    assert store.lookup("campbells") == {"158549": LookupEntry("9327329016668", 10)}


def test_store_survives_reopening(tmp_path: Path) -> None:
    BarcodeStore(tmp_path / "db.sqlite").save("coke", "001201", "2000000000015")
    reopened = BarcodeStore(tmp_path / "db.sqlite")
    assert reopened.lookup("coke") == {"001201": LookupEntry("2000000000015")}
