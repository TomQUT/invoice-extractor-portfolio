"""Command line: convert one PDF, or every PDF in a folder, into Tower CSV files.

Examples:
    python cli.py invoices/ --type distributors
    python cli.py invoice.pdf --type distributors --text-only
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from invoice_extractor.errors import InvoiceExtractorError
from invoice_extractor.llm_client import DeepSeekClient, InvoiceReader, LLMSettings
from invoice_extractor.models import ConversionResult
from invoice_extractor.pdf_text import extract_text
from invoice_extractor.pipeline import convert_text, write_result_csv
from invoice_extractor.profiles import PROFILES, InvoiceProfile, get_profile
from invoice_extractor.tower_csv import format_cost, format_date, format_quantity

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "output"
PDF_SUFFIXES = (".pdf",)
EXIT_OK = 0
EXIT_PROBLEM = 1
PREVIEW_ROW_LIMIT = 10
PREVIEW_DESCRIPTION_WIDTH = 32
RULE = "-" * 78


def build_argument_parser() -> argparse.ArgumentParser:
    """Command-line options."""
    parser = argparse.ArgumentParser(description="Convert supplier PDF invoices to Tower CSV.")
    parser.add_argument("source", type=Path, help="a PDF file or a folder of PDFs")
    parser.add_argument(
        "--type",
        dest="invoice_type",
        required=True,
        choices=sorted(PROFILES),
        help="which supplier's invoice layout this is",
    )
    parser.add_argument(
        "-o", "--output", type=Path, default=DEFAULT_OUTPUT_DIR, help="folder for the CSV files"
    )
    parser.add_argument(
        "--text-only", action="store_true", help="only print the PDF text (no DeepSeek call)"
    )
    parser.add_argument(
        "--json", action="store_true", help="also print the extracted invoice as JSON"
    )
    parser.add_argument("--force", action="store_true", help="write the CSV even if a check FAILs")
    parser.add_argument(
        "--thinking", action="store_true", help="turn on DeepSeek thinking (slower, for hard PDFs)"
    )
    parser.add_argument("--max-tokens", type=int, default=None, help="override DEEPSEEK_MAX_TOKENS")
    return parser


def find_pdfs(source: Path) -> list[Path]:
    """The PDF itself, or every PDF directly inside the folder, sorted by name."""
    if source.is_file():
        return [source]
    pdfs: list[Path] = []
    for path in sorted(source.iterdir()):
        if path.is_file() and path.suffix.lower() in PDF_SUFFIXES:
            pdfs.append(path)
    return pdfs


def print_checks(result: ConversionResult) -> None:
    """One line per check, with indented details."""
    for check in result.checks:
        print(f"  [{check.status.value}] {check.name}: {check.message}")
        for detail in check.details:
            print(f"         - {detail}")


def print_row_preview(result: ConversionResult) -> None:
    """The first few rows, so the user can eyeball the conversion."""
    print(f"  {len(result.rows)} rows. First {min(PREVIEW_ROW_LIMIT, len(result.rows))}:")
    for row in result.rows[:PREVIEW_ROW_LIMIT]:
        quantity = format_quantity(row.quantity)
        cost = format_cost(row.cost_inc_gst)
        description = row.description[:PREVIEW_DESCRIPTION_WIDTH]
        print(
            f"    {row.item_code:>6}  {description:<{PREVIEW_DESCRIPTION_WIDTH}} "
            f"qty {quantity:>4}  cost ${cost:>8}  {row.barcode}"
        )


def print_result(result: ConversionResult) -> None:
    """Header fields, checks and a row preview."""
    raw = result.raw
    invoice_date = raw.invoice_date
    if result.rows:
        invoice_date = format_date(result.rows[0].invoice_date)
    print(f"  Invoice {raw.invoice_number}  date {invoice_date}  ({raw.document_type})")
    print_checks(result)
    if result.rows:
        print_row_preview(result)


def process_pdf(
    pdf_path: Path,
    profile: InvoiceProfile,
    arguments: argparse.Namespace,
    reader: InvoiceReader | None,
) -> bool:
    """Convert one PDF. Returns True if a CSV was written (or text printed in --text-only)."""
    print(RULE)
    print(pdf_path.name)
    pdf_text = extract_text(pdf_path).joined()

    if arguments.text_only:
        print(pdf_text)
        return True

    result = convert_text(pdf_text, profile, reader, source_name=pdf_path.name)
    if arguments.json:
        print(json.dumps(dataclasses.asdict(result.raw), indent=2))
    print_result(result)

    try:
        output_path = write_result_csv(result, arguments.output, force=arguments.force)
    except InvoiceExtractorError as error:
        print(f"  NOT WRITTEN: {error}")
        return False

    if result.has_blocking_failure:
        print(f"  WRITTEN WITH --force despite FAIL: {output_path}")
    else:
        print(f"  Written: {output_path}")
    return True


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns a process exit code."""
    load_dotenv(PROJECT_DIR / ".env")
    arguments = build_argument_parser().parse_args(argv)

    if not arguments.source.exists():
        print(f"Not found: {arguments.source}")
        return EXIT_PROBLEM
    pdf_paths = find_pdfs(arguments.source)
    if not pdf_paths:
        print(f"No PDF files found in {arguments.source}")
        return EXIT_PROBLEM

    try:
        profile = get_profile(arguments.invoice_type)
        reader = profile.local_reader
        if not arguments.text_only and reader is None:
            settings = LLMSettings.from_environment(arguments.thinking, arguments.max_tokens)
            reader = DeepSeekClient(settings)
    except InvoiceExtractorError as error:
        print(f"Error: {error}")
        return EXIT_PROBLEM

    problem_count = 0
    for pdf_path in pdf_paths:
        try:
            succeeded = process_pdf(pdf_path, profile, arguments, reader)
        except InvoiceExtractorError as error:
            print(f"  ERROR: {error}")
            succeeded = False
        if not succeeded:
            problem_count += 1

    print(RULE)
    print(f"Done: {len(pdf_paths) - problem_count} of {len(pdf_paths)} invoice(s) converted.")
    if problem_count:
        return EXIT_PROBLEM
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
