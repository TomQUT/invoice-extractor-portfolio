"""End to end with a fake LLM: PDF -> text -> fake JSON -> rows -> checks -> CSV."""

from __future__ import annotations

from typing import Any

import pytest

from invoice_extractor.errors import NoTextError, ValidationFailed
from invoice_extractor.models import Status
from invoice_extractor.pipeline import convert, write_result_csv
from invoice_extractor.profiles import get_profile
from invoice_extractor.validation import CHECK_CONVERSION, CHECK_TOTALS
from tests.conftest import FAKE_PDF, GOLDEN_CSV, FakeReader

PROFILE = get_profile("distributors")


def status_of(result, check_name: str) -> Status:
    for check in result.checks:
        if check.name == check_name:
            return check.status
    raise AssertionError(f"check {check_name} not run")


def test_end_to_end_from_path(distributors_answer: dict[str, Any], tmp_path) -> None:
    reader = FakeReader(distributors_answer)
    result = convert(FAKE_PDF, PROFILE, reader)

    assert result.source_name == "fake_distributors_invoice.pdf"
    assert "===== PAGE 2 =====" in reader.received_texts[0]
    assert len(result.rows) == 8
    assert not result.has_blocking_failure
    assert write_result_csv(result, tmp_path).read_bytes() == GOLDEN_CSV.read_bytes()


def test_end_to_end_from_bytes(distributors_answer: dict[str, Any], fake_pdf_bytes: bytes) -> None:
    result = convert(fake_pdf_bytes, PROFILE, FakeReader(distributors_answer), source_name="a.pdf")
    assert result.source_name == "a.pdf"
    assert len(result.rows) == 8


def test_totals_failure_blocks_csv(distributors_answer: dict[str, Any], tmp_path) -> None:
    distributors_answer["lines"].pop(0)  # LLM "missed" a line
    result = convert(FAKE_PDF, PROFILE, FakeReader(distributors_answer))

    assert status_of(result, CHECK_TOTALS) is Status.FAIL
    with pytest.raises(ValidationFailed, match="Totals match invoice"):
        write_result_csv(result, tmp_path)
    assert not (tmp_path / "9900123.csv").exists()


def test_force_writes_despite_failure(distributors_answer: dict[str, Any], tmp_path) -> None:
    distributors_answer["lines"].pop(0)
    result = convert(FAKE_PDF, PROFILE, FakeReader(distributors_answer))
    assert write_result_csv(result, tmp_path, force=True).exists()


def test_mapping_error_becomes_a_failed_check(distributors_answer: dict[str, Any]) -> None:
    distributors_answer["invoice_date"] = "sometime"
    result = convert(FAKE_PDF, PROFILE, FakeReader(distributors_answer))
    assert result.rows == []
    assert result.checks[0].name == CHECK_CONVERSION
    assert result.checks[0].status is Status.FAIL
    assert "sometime" in result.checks[0].message


def test_non_pdf_raises_before_calling_llm(distributors_answer: dict[str, Any]) -> None:
    reader = FakeReader(distributors_answer)
    with pytest.raises(NoTextError):
        convert(b"not a pdf", PROFILE, reader)
    assert reader.received_texts == []
