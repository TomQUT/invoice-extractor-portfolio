"""Read the text layer of an exported (not scanned) PDF, keeping the visual column layout."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import pdfplumber
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

from invoice_extractor.errors import NoTextError

PAGE_SEPARATOR_TEMPLATE = "===== PAGE {number} ====="
# Fewer visible characters than this across the whole document means there is no real text
# layer, usually a scanned image, which this app does not OCR.
MINIMUM_TEXT_CHARACTERS = 20

PdfSource = str | Path | bytes | BinaryIO


@dataclass(frozen=True)
class PdfText:
    """Layout text of each page, in order."""

    pages: tuple[str, ...]

    def joined(self) -> str:
        """All pages in one string, each preceded by '===== PAGE n ====='."""
        parts: list[str] = []
        for index, page_text in enumerate(self.pages):
            parts.append(PAGE_SEPARATOR_TEMPLATE.format(number=index + 1))
            parts.append(page_text)
        return "\n".join(parts)


def open_source(source: PdfSource) -> str | Path | BinaryIO:
    """pdfplumber accepts paths and binary streams, so wrap raw bytes in a stream."""
    if isinstance(source, bytes):
        return io.BytesIO(source)
    return source


def count_visible_characters(pages: list[str]) -> int:
    """Number of non-whitespace characters across all pages."""
    total = 0
    for page_text in pages:
        for character in page_text:
            if not character.isspace():
                total += 1
    return total


def extract_text(source: PdfSource) -> PdfText:
    """Extract layout-preserving text from every page.

    Raises NoTextError if the file is not a PDF or has no text layer.
    """
    pages: list[str] = []
    try:
        with pdfplumber.open(open_source(source)) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text(layout=True) or ""
                pages.append(page_text)
    except (PdfminerException, PDFSyntaxError, ValueError, TypeError) as error:
        raise NoTextError(
            "This file could not be opened as a PDF. Check it is the invoice PDF and not "
            "another kind of file."
        ) from error

    if count_visible_characters(pages) < MINIMUM_TEXT_CHARACTERS:
        raise NoTextError(
            "This PDF has no readable text. It is probably a scanned image. Ask the supplier "
            "for the exported (emailed) PDF instead."
        )
    return PdfText(pages=tuple(pages))
