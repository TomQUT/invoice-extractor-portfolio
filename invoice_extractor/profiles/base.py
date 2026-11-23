"""The contract every supplier profile follows.

A profile knows one supplier's invoice layout. It defines what to extract from the PDF text and
turns the extracted data into ``TowerRow`` objects. It never writes CSV or decides the column
names, order or formatting. That is ``tower_csv.py``'s job.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from invoice_extractor.conversions import parse_optional_decimal
from invoice_extractor.models import RawInvoice
from invoice_extractor.tower_csv import TowerRow

if TYPE_CHECKING:
    from invoice_extractor.llm_client import InvoiceReader


class InvoiceProfile(ABC):
    """Abstract base class for one supplier's invoice layout."""

    #: Short id used as the web page's supplier choice value and in lookup file names.
    id: str = ""
    #: Human-readable name shown in the web dropdown.
    display_name: str = ""
    #: Supplier-specific guidance appended to the generic LLM rules.
    prompt_instructions: str = ""
    #: Example JSON structure shown to the LLM. Must include every key in
    #: models.COMMON_HEADER_KEYS / COMMON_LINE_KEYS / COMMON_CHARGE_KEYS.
    json_schema: dict[str, Any] = {}
    #: A reader for layouts that can be extracted directly from PDF text.
    local_reader: InvoiceReader | None = None
    #: True when Tower arrives this supplier's invoices by barcode. Every row then needs a
    #: barcode, taken from the invoice or from the barcode list (Barcodes page).
    requires_barcodes: bool = False

    @abstractmethod
    def looks_like(self, text: str) -> bool:
        """True if the PDF text appears to come from this supplier."""

    @abstractmethod
    def to_tower_rows(self, raw: RawInvoice) -> list[TowerRow]:
        """Convert the copied invoice into Tower rows. All arithmetic happens here, in Decimal.

        Raise ``ValidationFailed`` with a plain-English message if the data cannot be converted.
        """

    def printed_total_ex_gst(self, raw: RawInvoice) -> Decimal | None:
        """The invoice's printed total excluding GST, or None if it is not printed.

        Override when the supplier prints the total in parts.
        """
        return parse_optional_decimal(raw.total_ex_gst, "invoice total ex GST")

    def printed_total_inc_gst(self, raw: RawInvoice) -> Decimal | None:
        """The invoice's printed total including GST, or None if it is not printed."""
        return parse_optional_decimal(raw.total_inc_gst, "invoice total inc GST")
