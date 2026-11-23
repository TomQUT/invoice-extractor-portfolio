"""Plain data objects passed between the pipeline steps.

``RawInvoice`` holds what the LLM copied out of the PDF. Every value is a *string*, exactly as
printed, so nothing has been interpreted yet. Python turns them into numbers and dates later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from invoice_extractor.errors import LLMError
from invoice_extractor.tower_csv import InvoiceTotals, TowerRow, tower_csv_bytes

# Keys every profile's JSON schema must contain. Validation relies on them, so they are not
# supplier-specific. Anything else the model returns goes into the ``extra`` dicts.
COMMON_HEADER_KEYS: tuple[str, ...] = (
    "document_type",
    "invoice_number",
    "invoice_date",
    "total_ex_gst",
    "total_inc_gst",
)
COMMON_LINE_KEYS: tuple[str, ...] = (
    "description",
    "item_code",
    "barcode",
    "quantity",
    "unit_price_ex_gst",
    "line_total_ex_gst",
    "line_total_inc_gst",
    "note",
)
COMMON_CHARGE_KEYS: tuple[str, ...] = ("description", "total_ex_gst", "total_inc_gst")


def as_text(value: Any) -> str:
    """Turn a JSON value into a stripped string. Missing values become ''."""
    if value is None:
        return ""
    return str(value).strip()


def split_known_keys(data: dict[str, Any], known_keys: tuple[str, ...]) -> dict[str, str]:
    """Return the entries of ``data`` that are NOT in ``known_keys``, as text."""
    extra: dict[str, str] = {}
    for key, value in data.items():
        if key in known_keys:
            continue
        extra[key] = as_text(value)
    return extra


@dataclass(frozen=True)
class RawLine:
    """One stock line, copied verbatim from the invoice."""

    description: str
    item_code: str
    barcode: str
    quantity: str
    line_total_ex_gst: str
    line_total_inc_gst: str
    unit_price_ex_gst: str = ""  # price per invoiced (Sold As) unit, ex GST; "" if not printed
    note: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawLine:
        """Build from one element of the LLM's ``lines`` array."""
        return cls(
            description=as_text(data.get("description")),
            item_code=as_text(data.get("item_code")),
            barcode=as_text(data.get("barcode")),
            quantity=as_text(data.get("quantity")),
            line_total_ex_gst=as_text(data.get("line_total_ex_gst")),
            line_total_inc_gst=as_text(data.get("line_total_inc_gst")),
            unit_price_ex_gst=as_text(data.get("unit_price_ex_gst")),
            note=as_text(data.get("note")),
            extra=split_known_keys(data, COMMON_LINE_KEYS),
        )


@dataclass(frozen=True)
class RawCharge:
    """A non-stock charge (freight, handling fee). It counts toward totals but is not a CSV row."""

    description: str
    total_ex_gst: str
    total_inc_gst: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawCharge:
        """Build from one element of the LLM's ``charges`` array."""
        return cls(
            description=as_text(data.get("description")),
            total_ex_gst=as_text(data.get("total_ex_gst")),
            total_inc_gst=as_text(data.get("total_inc_gst")),
        )


@dataclass(frozen=True)
class RawInvoice:
    """The whole invoice as the LLM copied it."""

    document_type: str
    invoice_number: str
    invoice_date: str
    total_ex_gst: str
    total_inc_gst: str
    lines: tuple[RawLine, ...]
    charges: tuple[RawCharge, ...] = ()
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawInvoice:
        """Build from the parsed LLM JSON. Raises LLMError if the basic shape is wrong."""
        if not isinstance(data, dict):
            raise LLMError("DeepSeek did not return a JSON object. Try again.")

        raw_lines = data.get("lines")
        if not isinstance(raw_lines, list):
            raise LLMError("DeepSeek's answer has no 'lines' list, so no items could be read.")

        lines: list[RawLine] = []
        for item in raw_lines:
            if isinstance(item, dict):
                lines.append(RawLine.from_dict(item))

        charges: list[RawCharge] = []
        raw_charges = data.get("charges")
        if isinstance(raw_charges, list):
            for item in raw_charges:
                if isinstance(item, dict):
                    charges.append(RawCharge.from_dict(item))

        known_top_level_keys = COMMON_HEADER_KEYS + ("lines", "charges")
        return cls(
            document_type=as_text(data.get("document_type")),
            invoice_number=as_text(data.get("invoice_number")),
            invoice_date=as_text(data.get("invoice_date")),
            total_ex_gst=as_text(data.get("total_ex_gst")),
            total_inc_gst=as_text(data.get("total_inc_gst")),
            lines=tuple(lines),
            charges=tuple(charges),
            extra=split_known_keys(data, known_top_level_keys),
        )


class Status(str, Enum):
    """Outcome of one validation check."""

    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass(frozen=True)
class ValidationResult:
    """The outcome of one check, with a plain-English message and optional detail lines."""

    name: str
    status: Status
    message: str
    details: tuple[str, ...] = ()

    @property
    def blocks_csv(self) -> bool:
        """A FAIL stops the CSV from being offered for download."""
        return self.status is Status.FAIL


@dataclass
class ConversionResult:
    """Everything the web app needs to show and save one converted invoice."""

    source_name: str
    profile_id: str
    raw: RawInvoice
    rows: list[TowerRow]
    checks: list[ValidationResult]
    totals: InvoiceTotals | None = None

    @property
    def csv_bytes(self) -> bytes:
        """The Tower CSV for this invoice: its rows plus the invoice totals."""
        return tower_csv_bytes(self.rows, self.totals)

    @property
    def has_blocking_failure(self) -> bool:
        """True when any check FAILed."""
        for check in self.checks:
            if check.blocks_csv:
                return True
        return False

    @property
    def failed_checks(self) -> list[ValidationResult]:
        """Only the checks that FAILed."""
        failed: list[ValidationResult] = []
        for check in self.checks:
            if check.blocks_csv:
                failed.append(check)
        return failed

    @property
    def csv_filename(self) -> str:
        """``<invoice_number>.csv``, made safe for a file name."""
        safe_characters: list[str] = []
        for character in self.raw.invoice_number:
            if character.isalnum() or character in "-_":
                safe_characters.append(character)
        safe_number = "".join(safe_characters)
        if not safe_number:
            safe_number = "unknown-invoice"
        return f"{safe_number}.csv"
