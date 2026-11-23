"""Small Flask web app: pick the invoice type, drop PDFs, preview, download the Tower CSV.

Uploaded PDFs are processed in memory and never written to disk. Converted CSVs and the barcode
lookups are saved in a SQLite file (data/invoices.db by default), so downloads, the history list
and barcodes survive a restart. There is no login: run it on a trusted network only.

Run from the project folder:  python -m web.app      (development server)
                              python -m web.serve    (production server, Waitress)
"""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, render_template, request

from invoice_extractor.barcode_lookup import lookup_path
from invoice_extractor.conversions import parse_optional_decimal
from invoice_extractor.errors import InvoiceExtractorError, ValidationFailed
from invoice_extractor.llm_client import DeepSeekClient, InvoiceReader, LLMSettings
from invoice_extractor.models import ConversionResult, RawInvoice
from invoice_extractor.pipeline import convert
from invoice_extractor.profiles import PROFILES, InvoiceProfile, get_profile
from invoice_extractor.tower_csv import TOWER_COLUMNS, format_money, row_to_fields, tower_csv_bytes
from web.barcode_store import BarcodeStore
from web.storage import CsvStore

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5000
DEFAULT_DATABASE_PATH = PROJECT_DIR / "data" / "invoices.db"
DEFAULT_KEEP_DAYS = 365  # converted CSVs older than this are deleted when the app starts
HISTORY_LIMIT = 50  # how many past conversions the page lists
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB for a whole batch
PDF_MAGIC_BYTES = b"%PDF"
PDF_SUFFIX = ".pdf"
UPLOAD_FIELD = "files"
TYPE_FIELD = "invoice_type"
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
BARCODE_EXPORT_COLUMNS = (
    "Supplier Code",
    "Barcode",
    "Split Into",
    "Description",
    "Tower Item",
    "Note",
)
SUPPLIER_LOGOS = {
    "distributors": "suppliers/distributors.jpg",
    "coke": "suppliers/coke.png",
    "campbells": "suppliers/campbells.png",
}

ReaderFactory = Callable[[], InvoiceReader]


def database_path_from_environment() -> Path:
    """DATABASE_PATH in .env overrides the default data/invoices.db (relative to the project)."""
    configured = os.environ.get("DATABASE_PATH")
    if not configured:
        return DEFAULT_DATABASE_PATH
    path = Path(configured)
    return path if path.is_absolute() else PROJECT_DIR / path


def keep_days_from_environment() -> int:
    """KEEP_DAYS in .env: how long converted CSVs are kept (default 365)."""
    return int(os.environ.get("KEEP_DAYS", str(DEFAULT_KEEP_DAYS)))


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


def barcode_suppliers() -> list[InvoiceProfile]:
    """Suppliers whose invoices need barcodes from the lookup (Tower arrives them by barcode)."""
    return [profile for profile in PROFILES.values() if profile.requires_barcodes]


def missing_barcodes(result: ConversionResult, profile: InvoiceProfile) -> list[dict[str, str]]:
    """Products on this invoice that still need a barcode, once each, for the card's fix boxes."""
    if not profile.requires_barcodes:
        return []
    seen: set[str] = set()
    missing: list[dict[str, str]] = []
    for row in result.rows:
        if row.barcode.strip() or row.item_code in seen:
            continue
        seen.add(row.item_code)
        missing.append({"supplier_code": row.item_code, "description": row.description})
    return missing


def seed_barcodes(store: BarcodeStore, logger: Any) -> None:
    """First run: copy each supplier's lookups/<id>_barcodes.csv into the database."""
    for profile in barcode_suppliers():
        try:
            copied = store.seed_from_csv(profile.id, lookup_path(profile.id))
        except InvoiceExtractorError as error:
            logger.warning("Could not load the %s barcode list: %s", profile.display_name, error)
            continue
        if copied is not None:
            logger.info("Loaded %d %s barcodes from the CSV.", copied, profile.display_name)


def barcode_export_csv(store: BarcodeStore, supplier: str) -> bytes:
    """A supplier's barcode list as CSV (for backups, or to look at in Excel)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(BARCODE_EXPORT_COLUMNS)
    for entry in store.entries(supplier):
        writer.writerow(
            [
                entry.supplier_code,
                entry.barcode,
                entry.split_into or "",
                entry.description,
                entry.tower_item,
                entry.note,
            ]
        )
    return buffer.getvalue().encode("utf-8")


def result_card(
    result: ConversionResult, profile: InvoiceProfile, csv_store: CsvStore
) -> dict[str, Any]:
    """Everything the page needs to draw one invoice card."""
    blocked = result.has_blocking_failure or not result.rows
    totals = invoice_totals(result.raw, profile)
    download_url = None
    if not blocked:
        token = csv_store.add(
            result.csv_filename,
            tower_csv_bytes(result.rows),
            supplier=profile.display_name,
            source_name=result.source_name,
            invoice_number=result.raw.invoice_number,
            invoice_date=result.raw.invoice_date,
            total_inc_gst=totals["inc_gst"],
        )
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
        "supplier_id": profile.id,
        "ok": True,
        "error": None,
        "invoice_number": result.raw.invoice_number,
        "invoice_date": result.raw.invoice_date,
        "document_type": result.raw.document_type,
        "totals": totals,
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
        "missing_barcodes": missing_barcodes(result, profile),
        "csv_filename": result.csv_filename,
        "download_url": download_url,
    }


def create_app(
    reader_factory: ReaderFactory | None = None, database_path: Path | None = None
) -> Flask:
    """Application factory. Tests pass a fake reader_factory so no API calls are made."""
    load_dotenv(PROJECT_DIR / ".env")
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    database = database_path or database_path_from_environment()
    csv_store = CsvStore(database)
    csv_store.prune(keep_days_from_environment())
    barcode_store = BarcodeStore(database)
    seed_barcodes(barcode_store, app.logger)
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

    @app.get("/barcodes")
    def barcodes_page() -> str:
        suppliers = [
            {"id": profile.id, "name": profile.display_name, "logo": SUPPLIER_LOGOS.get(profile.id)}
            for profile in barcode_suppliers()
        ]
        return render_template("barcodes.html", suppliers=suppliers)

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
                lookup = barcode_store.lookup(profile.id) if profile.requires_barcodes else None
                result = convert(content, profile, reader, source_name=filename, lookup=lookup)
            except InvoiceExtractorError as error:
                cards.append(error_card(filename, str(error)))
                continue
            cards.append(result_card(result, profile, csv_store))

        return jsonify({"invoices": cards})

    @app.get("/history")
    def history() -> Response:
        entries = []
        for item in csv_store.recent(HISTORY_LIMIT):
            entries.append(
                {
                    "created_at": item.created_at,
                    "supplier": item.supplier,
                    "source_name": item.source_name,
                    "invoice_number": item.invoice_number,
                    "invoice_date": item.invoice_date,
                    "total_inc_gst": item.total_inc_gst,
                    "csv_filename": item.filename,
                    "download_url": f"/download/{item.token}",
                }
            )
        return jsonify({"history": entries})

    def barcode_supplier(supplier: str) -> InvoiceProfile:
        profile = PROFILES.get(supplier)
        if profile is None or not profile.requires_barcodes:
            abort(HTTP_NOT_FOUND)
        return profile

    @app.get("/api/barcodes/<supplier>")
    def list_barcodes(supplier: str) -> Response:
        barcode_supplier(supplier)
        entries = [entry.as_dict() for entry in barcode_store.entries(supplier)]
        return jsonify({"supplier": supplier, "barcodes": entries})

    @app.post("/api/barcodes/<supplier>")
    def save_barcode(supplier: str) -> tuple[Response, int] | Response:
        barcode_supplier(supplier)
        data = request.get_json(silent=True) or {}
        try:
            entry = barcode_store.save(
                supplier,
                str(data.get("supplier_code", "")),
                str(data.get("barcode", "")),
                split_into=data.get("split_into"),
                description=data.get("description", ""),
                tower_item=data.get("tower_item", ""),
                note=data.get("note", ""),
                keep_existing_details=bool(data.get("keep_existing_details")),
            )
        except ValidationFailed as error:
            return jsonify({"error": str(error)}), HTTP_BAD_REQUEST
        return jsonify({"barcode": entry.as_dict()})

    @app.delete("/api/barcodes/<supplier>/<path:supplier_code>")
    def delete_barcode(supplier: str, supplier_code: str) -> tuple[Response, int] | Response:
        barcode_supplier(supplier)
        if not barcode_store.delete(supplier, supplier_code):
            return jsonify({"error": "That product isn't in the list."}), HTTP_NOT_FOUND
        return jsonify({"deleted": supplier_code})

    @app.get("/barcodes/<supplier>.csv")
    def export_barcodes(supplier: str) -> Response:
        barcode_supplier(supplier)
        return Response(
            barcode_export_csv(barcode_store, supplier),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{supplier}_barcodes.csv"'},
        )

    @app.get("/download/<token>")
    def download(token: str) -> Response:
        stored = csv_store.get(token)
        if stored is None:
            abort(404)
        filename, content = stored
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
