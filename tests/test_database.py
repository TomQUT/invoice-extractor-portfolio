"""Database setup: ready before the app serves, safe to run on every start."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError

from web.database import (
    SCHEMA_VERSION,
    SEED_FILE,
    SEEDED_KEY,
    VERSION_KEY,
    barcodes,
    check_database,
    get_meta,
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
