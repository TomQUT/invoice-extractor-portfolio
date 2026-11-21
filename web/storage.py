"""SQLite store for finished Tower CSVs, so downloads and history survive a restart.

Only the finished CSV and a few header fields are stored. Uploaded PDFs are never saved.
One connection per call keeps it safe under the multi-threaded production server.
"""

from __future__ import annotations

import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversions (
    token          TEXT PRIMARY KEY,
    created_at     TEXT NOT NULL,
    supplier       TEXT NOT NULL,
    source_name    TEXT NOT NULL,
    invoice_number TEXT,
    invoice_date   TEXT,
    total_inc_gst  TEXT,
    filename       TEXT NOT NULL,
    content        BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS conversions_created_at ON conversions (created_at);
"""
BUSY_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class StoredConversion:
    """One row of history, without the CSV bytes."""

    token: str
    created_at: str
    supplier: str
    source_name: str
    invoice_number: str | None
    invoice_date: str | None
    total_inc_gst: str | None
    filename: str


class CsvStore:
    """Finished CSVs keyed by a random download token, kept in a SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS)

    def add(
        self,
        filename: str,
        content: bytes,
        *,
        supplier: str,
        source_name: str,
        invoice_number: str | None = None,
        invoice_date: str | None = None,
        total_inc_gst: str | None = None,
    ) -> str:
        """Store a CSV and return its download token."""
        token = secrets.token_urlsafe(16)
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO conversions (token, created_at, supplier, source_name,"
                " invoice_number, invoice_date, total_inc_gst, filename, content)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    token,
                    created_at,
                    supplier,
                    source_name,
                    invoice_number,
                    invoice_date,
                    total_inc_gst,
                    filename,
                    content,
                ),
            )
        return token

    def get(self, token: str) -> tuple[str, bytes] | None:
        """Return (filename, content) or None if the token is unknown or was pruned."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT filename, content FROM conversions WHERE token = ?", (token,)
            ).fetchone()
        if row is None:
            return None
        return row[0], bytes(row[1])

    def recent(self, limit: int) -> list[StoredConversion]:
        """Newest conversions first."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT token, created_at, supplier, source_name, invoice_number,"
                " invoice_date, total_inc_gst, filename FROM conversions"
                " ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [StoredConversion(*row) for row in rows]

    def prune(self, keep_days: int) -> int:
        """Delete conversions older than keep_days. Returns how many were removed."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "DELETE FROM conversions WHERE created_at < ?",
                (cutoff.isoformat(timespec="seconds"),),
            )
        return cursor.rowcount
