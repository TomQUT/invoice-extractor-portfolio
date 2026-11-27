"""Finished Tower CSVs, kept in the database so downloads and history survive a restart.

Only the finished CSV and a few header fields are stored. Uploaded PDFs are never saved.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, select

from web.database import conversions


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


HISTORY_COLUMNS = (
    conversions.c.token,
    conversions.c.created_at,
    conversions.c.supplier,
    conversions.c.source_name,
    conversions.c.invoice_number,
    conversions.c.invoice_date,
    conversions.c.total_inc_gst,
    conversions.c.filename,
)


def now_text() -> str:
    # Microseconds keep the newest-first order exact for CSVs saved in the same second.
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class CsvStore:
    """Finished CSVs keyed by a random download token."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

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
        with self.engine.begin() as connection:
            connection.execute(
                conversions.insert().values(
                    token=token,
                    created_at=now_text(),
                    supplier=supplier,
                    source_name=source_name,
                    invoice_number=invoice_number,
                    invoice_date=invoice_date,
                    total_inc_gst=total_inc_gst,
                    filename=filename,
                    content=content,
                )
            )
        return token

    def get(self, token: str) -> tuple[str, bytes] | None:
        """Return (filename, content) or None if the token is unknown or was pruned."""
        with self.engine.connect() as connection:
            row = connection.execute(
                select(conversions.c.filename, conversions.c.content).where(
                    conversions.c.token == token
                )
            ).first()
        if row is None:
            return None
        return row.filename, bytes(row.content)

    def recent(self, limit: int) -> list[StoredConversion]:
        """Newest conversions first."""
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(*HISTORY_COLUMNS).order_by(conversions.c.created_at.desc()).limit(limit)
            ).all()
        return [StoredConversion(*row) for row in rows]

    def prune(self, keep_days: int) -> int:
        """Delete conversions older than keep_days. Returns how many were removed."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
        with self.engine.begin() as connection:
            result = connection.execute(
                conversions.delete().where(
                    conversions.c.created_at < cutoff.isoformat(timespec="seconds")
                )
            )
        return result.rowcount
