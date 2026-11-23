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
from invoice_extractor.conversions import parse_optional_decimal, sum_decimals
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.llm_client import InvoiceReader
from invoice_extractor.models import ConversionResult, RawInvoice
from invoice_extractor.pdf_text import PdfSource, extract_text
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.rounding import balance_to_printed_total
from invoice_extractor.tower_csv import InvoiceTotals, TowerRow
from invoice_extractor.validation import conversion_failed, rounding_adjusted, run_all_checks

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


def printed_or_none(read_total, raw: RawInvoice):
    """A printed total, or None when the invoice doesn't give a readable one."""
    try:
        return read_total(raw)
    except ValidationFailed:
        return None


def invoice_totals_for_csv(raw: RawInvoice, profile: InvoiceProfile) -> InvoiceTotals:
    """Freight, GST and the invoice total, as printed, for the CSV's last three columns."""
    total_ex_gst = printed_or_none(profile.printed_total_ex_gst, raw)
    total_inc_gst = printed_or_none(profile.printed_total_inc_gst, raw)
    gst = None
    if total_ex_gst is not None and total_inc_gst is not None:
        gst = total_inc_gst - total_ex_gst

    # Tower's "Freight" box takes the amount including GST: it adds it to the invoice total
    # as given and takes 1/11 of it as GST. Fall back to the ex-GST figure only if no
    # inc-GST one is printed.
    fees: list = []
    for charge in raw.charges:
        amount = None
        for text in (charge.total_inc_gst, charge.total_ex_gst):
            try:
                amount = parse_optional_decimal(text, f"charge {charge.description}")
            except ValidationFailed:
                amount = None
            if amount is not None:
                break
        if amount is not None:
            fees.append(amount)
    return InvoiceTotals(
        freight_inc_gst=sum_decimals(fees),
        gst=gst,
        total_inc_gst=total_inc_gst,
    )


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

    totals = invoice_totals_for_csv(raw, profile)
    rows, adjustments = balance_to_printed_total(rows, totals)

    checks = run_all_checks(raw, rows, pdf_text, profile)
    if mapping_error is not None:
        checks.insert(0, conversion_failed(mapping_error))
    if adjustments:
        checks.append(rounding_adjusted([change.describe() for change in adjustments]))

    return ConversionResult(
        source_name=source_name,
        profile_id=profile.id,
        raw=raw,
        rows=rows,
        checks=checks,
        totals=totals,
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
