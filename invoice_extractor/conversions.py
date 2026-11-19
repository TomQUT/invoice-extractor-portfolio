"""Small, generic number and date conversions. Python does all arithmetic, never the LLM.

Everything uses Decimal so money never picks up binary floating-point errors.
"""

from __future__ import annotations

import datetime
from decimal import Decimal, InvalidOperation

from invoice_extractor.errors import ValidationFailed

ONE_HUNDRED = Decimal("100")
ZERO = Decimal("0")

# Date layouts seen on Australian supplier invoices. Profiles may pass their own list.
COMMON_DATE_FORMATS: tuple[str, ...] = (
    "%d %b %Y",  # 2 Sep 2026
    "%d %B %Y",  # 2 September 2026
    "%d/%m/%Y",  # 02/09/2026
    "%d/%m/%y",  # 02/09/26
    "%d-%m-%Y",  # 02-09-2026
    "%d.%m.%Y",  # 02.09.2026
    "%Y-%m-%d",  # 2026-09-02
    "%d-%b-%Y",  # 02-Sep-2026
    "%d-%b-%y",  # 02-Sep-26
)

CHARACTERS_TO_IGNORE_IN_NUMBERS = ("$", ",", " ")


def is_blank(text: str) -> bool:
    """True for '', whitespace or None-like text."""
    return text is None or text.strip() == ""


def parse_decimal(text: str, field_name: str) -> Decimal:
    """Parse printed money/quantity text such as '$1,234.50', '-2.000', '(3.00)' or '3.00-'.

    Raises ValidationFailed with a readable message if the text is not a number.
    """
    if is_blank(text):
        raise ValidationFailed(f"The {field_name} is missing.")

    cleaned = text.strip()
    for character in CHARACTERS_TO_IGNORE_IN_NUMBERS:
        cleaned = cleaned.replace(character, "")

    is_negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        # Accounting style: (3.00) means -3.00
        is_negative = True
        cleaned = cleaned[1:-1]
    elif cleaned.endswith("-"):
        # Some accounting exports print credits as 3.00-
        is_negative = True
        cleaned = cleaned[:-1]

    try:
        value = Decimal(cleaned)
    except InvalidOperation as error:
        raise ValidationFailed(f"The {field_name} '{text}' is not a number.") from error

    if is_negative:
        return -abs(value)
    return value


def parse_optional_decimal(text: str, field_name: str) -> Decimal | None:
    """Like parse_decimal, but blank text gives None instead of an error."""
    if is_blank(text):
        return None
    return parse_decimal(text, field_name)


def parse_date(text: str, formats: tuple[str, ...] = COMMON_DATE_FORMATS) -> datetime.date:
    """Parse a printed date by trying each format in turn."""
    if is_blank(text):
        raise ValidationFailed("The invoice date is missing.")

    # Collapse runs of spaces: PDF text often has "2  Sep  2026".
    cleaned = " ".join(text.split())
    for date_format in formats:
        try:
            return datetime.datetime.strptime(cleaned, date_format).date()
        except ValueError:
            continue
    raise ValidationFailed(f"Could not read the invoice date '{text}'.")


def add_gst(amount_ex_gst: Decimal, gst_rate_percent: Decimal) -> Decimal:
    """Convert an ex-GST amount to inc-GST, e.g. (10.00, 10) -> 11.00."""
    return amount_ex_gst * (1 + gst_rate_percent / ONE_HUNDRED)


def unit_cost(line_total: Decimal, quantity: Decimal) -> Decimal:
    """Line total ÷ quantity, always positive (credits carry their sign on the quantity)."""
    if quantity == ZERO:
        raise ValidationFailed("Cannot work out a unit cost for a line with zero quantity.")
    return abs(line_total) / abs(quantity)


def sum_decimals(values: list[Decimal]) -> Decimal:
    """Add up a list of Decimals (sum() would start from int 0, which is fine but less explicit)."""
    total = ZERO
    for value in values:
        total += value
    return total
