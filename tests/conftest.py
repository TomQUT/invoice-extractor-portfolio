"""Shared test helpers. Everything is offline: DeepSeek is replaced by FakeReader."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from invoice_extractor.models import RawInvoice
from invoice_extractor.profiles.base import InvoiceProfile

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


@pytest.fixture(autouse=True)
def isolated_lookup_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """Point barcode lookups at an empty folder so a real lookups/ file never affects tests."""
    folder = tmp_path_factory.mktemp("lookups")
    monkeypatch.setenv("INVOICE_LOOKUP_DIR", str(folder))
    return folder


@pytest.fixture(autouse=True)
def isolated_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own SQLite file, so tests never touch data/invoices.db."""
    database = tmp_path / "invoices.db"
    monkeypatch.setenv("DATABASE_PATH", str(database))
    return database
