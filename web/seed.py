"""Write the barcode lists as SQL, for db/seed_barcodes.sql (what a new database starts with).

    python -m web.seed > db/seed_barcodes.sql

reads the barcodes from the app's database (DATABASE_URL, or the local SQLite file) and prints
one INSERT per product. Run it after building up the lists in the shop so a fresh install starts
with everything you have scanned. The statements use plain SQL that PostgreSQL and SQLite both
understand, and ON CONFLICT DO NOTHING so they never overwrite an existing product.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable

from sqlalchemy import Engine, select

from web.database import barcodes, database_url_from_environment, make_engine

COLUMNS = (
    "supplier",
    "code_key",
    "supplier_code",
    "barcode",
    "split_into",
    "description",
    "tower_item",
    "note",
    "updated_at",
)
HEADER = (
    "-- Starting barcode lists, loaded once into a new database (see web/database.py).\n"
    "-- One statement per line. Regenerate with: python -m web.seed > db/seed_barcodes.sql\n"
)


def sql_literal(value: object) -> str:
    """A value as an SQL literal: NULL, a number, or a quoted string with '' for quotes."""
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    text = str(value).replace("\n", " ").replace("\r", " ")
    return "'" + text.replace("'", "''") + "'"


def insert_statement(row: dict[str, object]) -> str:
    values = ", ".join(sql_literal(row[column]) for column in COLUMNS)
    return (
        f"INSERT INTO barcodes ({', '.join(COLUMNS)}) VALUES ({values})"
        " ON CONFLICT (supplier, code_key) DO NOTHING;"
    )


def seed_sql(rows: Iterable[dict[str, object]]) -> str:
    """The whole seed file for these rows, sorted so diffs stay readable."""
    ordered = sorted(rows, key=lambda row: (str(row["supplier"]), str(row["code_key"])))
    return HEADER + "".join(insert_statement(row) + "\n" for row in ordered)


def export_seed(engine: Engine) -> str:
    with engine.connect() as connection:
        rows = [dict(row._mapping) for row in connection.execute(select(barcodes))]
    return seed_sql(rows)


def main() -> None:
    sys.stdout.write(export_seed(make_engine(database_url_from_environment())))


if __name__ == "__main__":
    main()
