"""Wires the steps together: PDF -> text -> LLM JSON -> profile -> TowerRows -> checks."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from invoice_extractor.barcode_lookup import (
    LookupEntry,
    apply_lookup,
    load_barcode_lookup,
    lookup_path,
)
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.llm_client import InvoiceReader
from invoice_extractor.models import ConversionResult, RawInvoice
from invoice_extractor.pdf_text import PdfSource, extract_text
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.tower_csv import TowerRow
from invoice_extractor.validation import conversion_failed, run_all_checks

DEFAULT_SOURCE_NAME = "invoice.pdf"


def map_rows(raw: RawInvoice, profile: InvoiceProfile) -> tuple[list[TowerRow], str | None]:
    """Run the profile. Returns (rows, error message). Rows are empty when it failed."""
    try:
        return profile.to_tower_rows(raw), None
    except ValidationFailed as error:
        return [], str(error)


def add_lookup_barcodes(
    rows: list[TowerRow],
    profile: InvoiceProfile,
    lookup: Mapping[str, LookupEntry] | None = None,
) -> tuple[list[TowerRow], str | None]:
    """Apply case splits and missing barcodes from the lookup.

    The web app passes its database lookup. Without one, lookups/<profile id>_barcodes.csv is
    read, if it exists.
    """
    if lookup is None:
        try:
            lookup = load_barcode_lookup(lookup_path(profile.id))
        except ValidationFailed as error:
            return rows, str(error)
    return apply_lookup(rows, lookup), None


def convert_text(
    pdf_text: str,
    profile: InvoiceProfile,
    reader: InvoiceReader,
    source_name: str = DEFAULT_SOURCE_NAME,
    lookup: Mapping[str, LookupEntry] | None = None,
) -> ConversionResult:
    """Convert already-extracted invoice text. Raises LLMError if DeepSeek fails."""
    raw = reader.extract(pdf_text, profile)
    rows, mapping_error = map_rows(raw, profile)
    if mapping_error is None:
        rows, mapping_error = add_lookup_barcodes(rows, profile, lookup)

    checks = run_all_checks(raw, rows, pdf_text, profile)
    if mapping_error is not None:
        checks.insert(0, conversion_failed(mapping_error))

    return ConversionResult(
        source_name=source_name,
        profile_id=profile.id,
        raw=raw,
        rows=rows,
        checks=checks,
    )


def convert(
    pdf: PdfSource,
    profile: InvoiceProfile,
    reader: InvoiceReader,
    source_name: str | None = None,
    lookup: Mapping[str, LookupEntry] | None = None,
) -> ConversionResult:
    """Convert one PDF (path, bytes or binary stream). Raises NoTextError or LLMError."""
    if source_name is None:
        source_name = DEFAULT_SOURCE_NAME
        if isinstance(pdf, str | Path):
            source_name = Path(pdf).name
    pdf_text = extract_text(pdf).joined()
    return convert_text(pdf_text, profile, reader, source_name, lookup)
