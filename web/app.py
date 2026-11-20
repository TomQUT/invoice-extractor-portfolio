"""Small Flask web app: pick the invoice type, drop PDFs, preview, download the Tower CSV.

Uploaded PDFs are processed in memory and never written to disk. Converted CSVs are kept in a
small in-memory cache so the "Download" button can fetch them. There is no login: run it on a
trusted network only.

Run from the project folder:  python -m web.app
"""

from __future__ import annotations

import os
import secrets
from collections import OrderedDict
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, render_template, request

from invoice_extractor.conversions import parse_optional_decimal
from invoice_extractor.errors import InvoiceExtractorError, ValidationFailed
from invoice_extractor.llm_client import DeepSeekClient, InvoiceReader, LLMSettings
from invoice_extractor.models import ConversionResult, RawInvoice
from invoice_extractor.pipeline import convert
from invoice_extractor.profiles import PROFILES, InvoiceProfile, get_profile
from invoice_extractor.tower_csv import TOWER_COLUMNS, format_money, row_to_fields, tower_csv_bytes

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5000
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB for a whole batch
MAX_CACHED_CSVS = 100  # oldest downloads are forgotten after this many conversions
PDF_MAGIC_BYTES = b"%PDF"
PDF_SUFFIX = ".pdf"
UPLOAD_FIELD = "files"
TYPE_FIELD = "invoice_type"
HTTP_BAD_REQUEST = 400
SUPPLIER_LOGOS = {
    "distributors": "suppliers/distributors.jpg",
    "coke": "suppliers/coke.png",
    "campbells": "suppliers/campbells.png",
}

ReaderFactory = Callable[[], InvoiceReader]


class CsvCache:
    """Bounded in-memory store of finished CSVs, keyed by a random token."""

    def __init__(self, max_items: int = MAX_CACHED_CSVS) -> None:
        self.max_items = max_items
        self.items: OrderedDict[str, tuple[str, bytes]] = OrderedDict()

    def add(self, filename: str, content: bytes) -> str:
        """Store a CSV and return its download token."""
        token = secrets.token_urlsafe(16)
        self.items[token] = (filename, content)
        while len(self.items) > self.max_items:
            self.items.popitem(last=False)
        return token

    def get(self, token: str) -> tuple[str, bytes] | None:
        """Return (filename, content) or None if unknown/expired."""
        return self.items.get(token)


def default_reader_factory() -> InvoiceReader:
    """Build a DeepSeek client from .env. Done per request so a missing key shows on the card."""
    return DeepSeekClient(LLMSettings.from_environment())


def is_pdf_upload(filename: str, content: bytes) -> bool:
    """Accept only files named .pdf whose bytes really start like a PDF."""
    if not filename.lower().endswith(PDF_SUFFIX):
        return False
    return content.startswith(PDF_MAGIC_BYTES)


def error_card(filename: str, message: str) -> dict[str, Any]:
    """A card for a file that could not be converted."""
    return {"source_name": filename, "ok": False, "error": message}


def display_amount(value: Decimal | str | None) -> str | None:
    """Format a printed or parsed amount for the browser, leaving missing amounts blank."""
    if isinstance(value, str):
        try:
            value = parse_optional_decimal(value, "invoice amount")
        except ValidationFailed:
            return None
    if value is None or not value.is_finite():
        return None
    rounded = Decimal(format_money(value))
    sign = "-" if rounded < 0 else ""
    return f"{sign}${abs(rounded):,}"


def invoice_totals(raw: RawInvoice, profile: InvoiceProfile) -> dict[str, str | None]:
    """Use the same invoice figures as validation, even when validation blocks export."""
    try:
        subtotal = profile.printed_total_ex_gst(raw)
    except ValidationFailed:
        subtotal = None
    try:
        total = profile.printed_total_inc_gst(raw)
    except ValidationFailed:
        total = None

    gst = None
    if subtotal is not None and subtotal.is_finite() and total is not None and total.is_finite():
        gst = total - subtotal
    return {
        "ex_gst": display_amount(subtotal),
        "gst": display_amount(gst),
        "inc_gst": display_amount(total),
    }


def result_card(
    result: ConversionResult, profile: InvoiceProfile, csv_cache: CsvCache
) -> dict[str, Any]:
    """Everything the page needs to draw one invoice card."""
    blocked = result.has_blocking_failure or not result.rows
    download_url = None
    if not blocked:
        token = csv_cache.add(result.csv_filename, tower_csv_bytes(result.rows))
        download_url = f"/download/{token}"

    checks: list[dict[str, Any]] = []
    for check in result.checks:
        checks.append(
            {
                "name": check.name,
                "status": check.status.value,
                "message": check.message,
                "details": list(check.details),
            }
        )

    rows: list[list[str]] = []
    for row in result.rows:
        rows.append(row_to_fields(row))

    return {
        "source_name": result.source_name,
        "supplier": profile.display_name,
        "ok": True,
        "error": None,
        "invoice_number": result.raw.invoice_number,
        "invoice_date": result.raw.invoice_date,
        "document_type": result.raw.document_type,
        "totals": invoice_totals(result.raw, profile),
        "charges": [
            {
                "description": charge.description,
                "ex_gst": display_amount(charge.total_ex_gst),
                "inc_gst": display_amount(charge.total_inc_gst),
            }
            for charge in result.raw.charges
        ],
        "checks": checks,
        "columns": list(TOWER_COLUMNS),
        "rows": rows,
        "blocked": blocked,
        "csv_filename": result.csv_filename,
        "download_url": download_url,
    }


def create_app(reader_factory: ReaderFactory | None = None) -> Flask:
    """Application factory. Tests pass a fake reader_factory so no API calls are made."""
    load_dotenv(PROJECT_DIR / ".env")
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    csv_cache = CsvCache()
    make_reader = reader_factory or default_reader_factory

    @app.get("/")
    def index() -> str:
        profile_choices = []
        for profile in PROFILES.values():
            profile_choices.append(
                {
                    "id": profile.id,
                    "name": profile.display_name,
                    "logo": SUPPLIER_LOGOS.get(profile.id),
                }
            )
        return render_template("index.html", profiles=profile_choices)

    @app.post("/convert")
    def convert_uploads() -> tuple[Response, int] | Response:
        try:
            profile = get_profile(request.form.get(TYPE_FIELD, ""))
        except InvoiceExtractorError as error:
            return jsonify({"error": str(error)}), HTTP_BAD_REQUEST

        uploads = request.files.getlist(UPLOAD_FIELD)
        if not uploads:
            return jsonify({"error": "No files were uploaded."}), HTTP_BAD_REQUEST

        cards: list[dict[str, Any]] = []
        for upload in uploads:
            filename = upload.filename or "unnamed file"
            content = upload.read()  # bytes in memory only; never saved
            if not is_pdf_upload(filename, content):
                cards.append(
                    error_card(filename, "Not a PDF file. Only PDF invoices are accepted.")
                )
                continue
            try:
                reader = profile.local_reader or make_reader()
                result = convert(content, profile, reader, source_name=filename)
            except InvoiceExtractorError as error:
                cards.append(error_card(filename, str(error)))
                continue
            cards.append(result_card(result, profile, csv_cache))

        return jsonify({"invoices": cards})

    @app.get("/download/<token>")
    def download(token: str) -> Response:
        cached = csv_cache.get(token)
        if cached is None:
            abort(404)
        filename, content = cached
        return Response(
            content,
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return app


def main() -> None:
    """Run the development server. HOST=0.0.0.0 exposes it to the store LAN."""
    app = create_app()
    host = os.environ.get("HOST", DEFAULT_HOST)
    port = int(os.environ.get("PORT", str(DEFAULT_PORT)))
    app.run(host=host, port=port, debug=False)


if __name__ == "__main__":
    main()
