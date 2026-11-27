"""The app's database: PostgreSQL in the shop, SQLite for development and tests.

In the shop the database is its own always-on container (see docker-compose.yml) and the app is
given DATABASE_URL, e.g. postgresql+psycopg://invoice:secret@db:5432/invoices. Without
DATABASE_URL the app uses a SQLite file (DATABASE_PATH, default data/invoices.db), so it still
runs on a laptop with no database server.

Both use the same tables and the same SQL. Before the app serves a single request,
prepare_database() waits for the database, creates the tables and loads the starting barcode
lists from db/seed_barcodes.sql (once, on a new database).
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from sqlalchemy import (
    Column,
    Engine,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    event,
    select,
    text,
)
from sqlalchemy.exc import OperationalError

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE_PATH = PROJECT_DIR / "data" / "invoices.db"
SEED_FILE = PROJECT_DIR / "db" / "seed_barcodes.sql"
SCHEMA_VERSION = "1"
SEEDED_KEY = "barcodes_seeded"
VERSION_KEY = "schema_version"
CONNECT_TIMEOUT_SECONDS = 90  # how long to wait for the database container at startup
SQLITE_BUSY_TIMEOUT_SECONDS = 10

logger = logging.getLogger("invoice_extractor.database")

metadata = MetaData()

conversions = Table(
    "conversions",
    metadata,
    Column("token", String(64), primary_key=True),
    Column("created_at", String(32), nullable=False, index=True),
    Column("supplier", Text, nullable=False),
    Column("source_name", Text, nullable=False),
    Column("invoice_number", Text),
    Column("invoice_date", Text),
    Column("total_inc_gst", Text),
    Column("filename", Text, nullable=False),
    Column("content", LargeBinary, nullable=False),
)

barcodes = Table(
    "barcodes",
    metadata,
    Column("supplier", String(40), primary_key=True),
    Column("code_key", String(60), primary_key=True),
    Column("supplier_code", String(60), nullable=False),
    Column("barcode", String(20), nullable=False, server_default=""),
    Column("split_into", Integer),
    Column("description", Text, nullable=False, server_default=""),
    Column("tower_item", Text, nullable=False, server_default=""),
    Column("note", Text, nullable=False, server_default=""),
    Column("updated_at", String(32), nullable=False),
)

app_meta = Table(
    "app_meta",
    metadata,
    Column("key", String(60), primary_key=True),
    Column("value", Text, nullable=False),
)


def database_url_from_environment() -> str:
    """DATABASE_URL if set (the shop), otherwise a SQLite file (DATABASE_PATH)."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    configured = os.environ.get("DATABASE_PATH", "").strip()
    path = Path(configured) if configured else DEFAULT_DATABASE_PATH
    if not path.is_absolute():
        path = PROJECT_DIR / path
    return sqlite_url(path)


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def make_engine(url: str) -> Engine:
    """An engine for either database. SQLite gets WAL mode and a busy timeout."""
    if url.startswith("sqlite"):
        database = url.split("///", 1)[-1]
        if database and database != ":memory:":
            Path(database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            url, connect_args={"timeout": SQLITE_BUSY_TIMEOUT_SECONDS, "check_same_thread": False}
        )

        @event.listens_for(engine, "connect")
        def _sqlite_settings(connection, _record) -> None:  # pragma: no cover - driver hook
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        return engine
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def wait_for_database(engine: Engine, timeout: float = CONNECT_TIMEOUT_SECONDS) -> None:
    """Keep trying until the database accepts connections (the container may still be starting)."""
    deadline = time.monotonic() + timeout
    delay = 1.0
    while True:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return
        except OperationalError:
            if time.monotonic() >= deadline:
                raise
            logger.info("Waiting for the database...")
            time.sleep(delay)
            delay = min(delay * 1.5, 5.0)


def get_meta(engine: Engine, key: str) -> str | None:
    with engine.connect() as connection:
        return connection.execute(
            select(app_meta.c.value).where(app_meta.c.key == key)
        ).scalar_one_or_none()


def set_meta(connection, key: str, value: str) -> None:
    connection.execute(app_meta.delete().where(app_meta.c.key == key))
    connection.execute(app_meta.insert().values(key=key, value=value))


def seed_statements(seed_file: Path = SEED_FILE) -> list[str]:
    """The INSERT statements in the seed file, one per line (comments and blanks skipped)."""
    if not seed_file.exists():
        return []
    statements: list[str] = []
    for line in seed_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("--"):
            statements.append(stripped.rstrip(";"))
    return statements


def prepare_database(engine: Engine, seed_file: Path = SEED_FILE) -> None:
    """Make the database ready before the app serves: tables, schema version, starting barcodes.

    Safe to run on every start: tables are only created if missing, and the barcode seed is
    loaded once per database (it never overwrites barcodes edited on the Barcodes page).
    """
    wait_for_database(engine)
    metadata.create_all(engine)
    with engine.begin() as connection:
        set_meta(connection, VERSION_KEY, SCHEMA_VERSION)
    if get_meta(engine, SEEDED_KEY) is not None:
        return
    statements = seed_statements(seed_file)
    with engine.begin() as connection:
        # Run each statement exactly as written: the raw driver cursor does no placeholder
        # substitution, so a "%" or ":" in a product description is just text.
        cursor = connection.connection.cursor()
        for statement in statements:
            cursor.execute(statement)
        cursor.close()
        set_meta(connection, SEEDED_KEY, str(len(statements)))
    logger.info("Loaded %d starting barcodes into the database.", len(statements))


def check_database(engine: Engine) -> bool:
    """True when the database answers (used by the /healthz route)."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except OperationalError:
        return False
    return True
