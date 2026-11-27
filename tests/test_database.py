"""Database setup: ready before the app serves, safe to run on every start."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError

from invoice_extractor.barcode_lookup import normalize_supplier_code
from invoice_extractor.profiles import PROFILES
from web.barcode_store import clean_barcode
from web.database import (
    SCHEMA_VERSION,
    SEED_FILE,
    SEEDED_KEY,
    VERSION_KEY,
    barcodes,
    check_database,
    get_meta,
    make_engine,
    prepare_database,
    seed_statements,
    wait_for_database,
)

SEED_LINE = (
    "INSERT INTO barcodes (supplier, code_key, supplier_code, barcode, split_into, description,"
    " tower_item, note, updated_at) VALUES ('coke', '1201', '001201', '2000000000015', NULL,"
    " 'FAKE COLA', '', '', '2026-01-01T00:00:00+00:00')"
    " ON CONFLICT (supplier, code_key) DO NOTHING;"
)


def barcode_count(engine) -> int:
    with engine.connect() as connection:
        return connection.execute(select(func.count()).select_from(barcodes)).scalar_one()


def test_prepare_creates_tables_records_version_and_seeds_once(engine, tmp_path: Path) -> None:
    seed = tmp_path / "seed.sql"
    seed.write_text("-- comment\n\n" + SEED_LINE + "\n", encoding="utf-8")

    # The fixture already prepared this database with no seed, so start a fresh one.
    with engine.begin() as connection:
        connection.execute(barcodes.delete())
        connection.exec_driver_sql("DELETE FROM app_meta")
    prepare_database(engine, seed)
    assert get_meta(engine, VERSION_KEY) == SCHEMA_VERSION
    assert get_meta(engine, SEEDED_KEY) == "1"
    assert barcode_count(engine) == 1

    with engine.begin() as connection:
        connection.execute(barcodes.delete())
    prepare_database(engine, seed)  # a restart: the seed is not loaded again
    assert barcode_count(engine) == 0


def test_seed_file_has_one_statement_per_line() -> None:
    statements = seed_statements(SEED_FILE)
    assert statements, "db/seed_barcodes.sql is empty"
    assert all(statement.startswith("INSERT INTO barcodes ") for statement in statements)
    assert seed_statements(Path("does-not-exist.sql")) == []


def test_health_check_and_waiting_for_an_unreachable_database(engine) -> None:
    assert check_database(engine) is True
    missing = create_engine("sqlite:///" + str(Path("no-such-folder") / "x" / "db.sqlite"))
    assert check_database(missing) is False
    with pytest.raises(OperationalError):
        wait_for_database(missing, timeout=0)


def test_starting_barcode_list_is_clean() -> None:
    """Every product in db/seed_barcodes.sql would be accepted by the Barcodes page."""
    engine = make_engine("sqlite://")
    prepare_database(engine, SEED_FILE)
    with engine.connect() as connection:
        rows = connection.execute(select(barcodes)).mappings().all()
    assert rows

    allowed_suppliers = {profile.id for profile in PROFILES.values() if profile.requires_barcodes}
    seen_barcodes: dict[tuple[str, str], str] = {}
    for row in rows:
        label = f"{row['supplier']} {row['supplier_code']} {row['description']}"
        assert row["supplier"] in allowed_suppliers, label
        assert row["code_key"] == normalize_supplier_code(row["supplier_code"]), label
        assert clean_barcode(row["barcode"]) == row["barcode"], label  # valid shop barcode
        assert row["split_into"] is None or row["split_into"] >= 2, label
        key = (row["supplier"], row["barcode"])
        assert key not in seen_barcodes, f"{label} has the same barcode as {seen_barcodes[key]}"
        seen_barcodes[key] = row["supplier_code"]
