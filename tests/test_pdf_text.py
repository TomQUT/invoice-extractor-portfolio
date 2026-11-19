"""PDF text extraction on the fake fixture."""

from __future__ import annotations

import pytest

from invoice_extractor.errors import NoTextError
from invoice_extractor.pdf_text import PdfText, extract_text
from tests.conftest import FAKE_PDF


def test_extracts_every_page_from_path() -> None:
    pdf_text = extract_text(FAKE_PDF)
    assert len(pdf_text.pages) == 2
    assert "FAKE CHOC BAR 50G (24)" in pdf_text.pages[0]
    assert "FAKE ENERGY DRINK 250ML (24)" in pdf_text.pages[1]


def test_layout_keeps_line_items_on_one_line() -> None:
    page_one = extract_text(FAKE_PDF).pages[0]
    matching = [line for line in page_one.splitlines() if "2000000000015" in line]
    assert len(matching) == 1
    assert "01234" in matching[0]
    assert "39.60" in matching[0]


def test_extracts_from_bytes(fake_pdf_bytes: bytes) -> None:
    assert "Document No: 9900123" in extract_text(fake_pdf_bytes).joined()


def test_joined_adds_page_markers() -> None:
    joined = PdfText(pages=("first", "second")).joined()
    assert joined == "===== PAGE 1 =====\nfirst\n===== PAGE 2 =====\nsecond"


def test_non_pdf_bytes_raise_no_text_error() -> None:
    with pytest.raises(NoTextError):
        extract_text(b"this is not a pdf at all")


def test_pdf_without_text_raises_no_text_error(tmp_path) -> None:
    from reportlab.pdfgen import canvas

    blank_pdf = tmp_path / "blank.pdf"
    page = canvas.Canvas(str(blank_pdf))
    page.rect(100, 100, 200, 200)  # a drawing but no text, like a scanned image
    page.save()
    with pytest.raises(NoTextError, match="scanned"):
        extract_text(blank_pdf)
