"""Shared test helpers. Everything is offline: DeepSeek is replaced by FakeReader."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from invoice_extractor.models import RawInvoice
from invoice_extractor.profiles.base import InvoiceProfile
from web.database import make_engine, metadata, prepare_database, sqlite_url

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "fixtures"
GOLDEN_CSV = TESTS_DIR / "golden" / "tower_expected.csv"
FAKE_PDF = FIXTURES_DIR / "fake_distributors_invoice.pdf"


def llm_fixture_path(profile_id: str) -> Path:
    """Path to an invented LLM answer for a profile that uses DeepSeek."""
    return FIXTURES_DIR / f"fake_{profile_id}_llm.json"


def load_llm_fixture(profile_id: str) -> dict[str, Any]:
    """The canned JSON a perfect LLM would return for that profile's fake invoice."""
    return json.loads(llm_fixture_path(profile_id).read_text(encoding="utf-8"))


class FakeReader:
    """Stands in for DeepSeekClient: returns canned JSON and records what it was sent."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.received_texts: list[str] = []

    def extract(self, invoice_text: str, profile: InvoiceProfile) -> RawInvoice:
        self.received_texts.append(invoice_text)
        return RawInvoice.from_dict(self.answer)


@pytest.fixture
def distributors_answer() -> dict[str, Any]:
    """A fresh copy of the fake Distributors LLM answer (tests may modify it)."""
    return load_llm_fixture("distributors")


@pytest.fixture
def distributors_raw(distributors_answer: dict[str, Any]) -> RawInvoice:
    return RawInvoice.from_dict(distributors_answer)


@pytest.fixture
def fake_pdf_bytes() -> bytes:
    return FAKE_PDF.read_bytes()


TEST_DATABASE_URL_VARIABLE = "TEST_DATABASE_URL"


@pytest.fixture(autouse=True)
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Every test gets an empty database and no starting barcodes.

    Locally that is a fresh SQLite file. When TEST_DATABASE_URL is set (CI's PostgreSQL service)
    that database is emptied first, so the same tests prove the app works on PostgreSQL.
    """
    url = os.environ.get(TEST_DATABASE_URL_VARIABLE, "").strip()
    if url:
        engine = create_engine(url, poolclass=NullPool)
        metadata.drop_all(engine)
        engine.dispose()
        # One connection per use, so dozens of test apps don't exhaust PostgreSQL.
        monkeypatch.setattr(
            "web.app.make_engine",
            lambda database_url: create_engine(database_url, poolclass=NullPool),
        )
    else:
        url = sqlite_url(tmp_path / "invoices.db")
    monkeypatch.setenv("DATABASE_URL", url)
    empty_seed = tmp_path / "empty_seed.sql"
    empty_seed.write_text("", encoding="utf-8")
    monkeypatch.setenv("BARCODE_SEED_FILE", str(empty_seed))
    return url


@pytest.fixture
def engine(database_url: str):
    """A ready database (tables created, no starting barcodes) for store tests."""
    if database_url.startswith("sqlite"):
        engine = make_engine(database_url)
    else:
        engine = create_engine(database_url, poolclass=NullPool)
    prepare_database(engine, Path(os.environ["BARCODE_SEED_FILE"]))
    yield engine
    engine.dispose()
