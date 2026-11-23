"""Checks run before a CSV is written. Each returns one ValidationResult.

FAIL disables the CSV download in the web app. WARN is shown to the user but does not
block. Nothing here is supplier-specific: anything a supplier does differently is
asked of the profile.
"""

from __future__ import annotations

from decimal import Decimal

from invoice_extractor.conversions import ZERO, is_blank, parse_decimal, sum_decimals
from invoice_extractor.errors import ValidationFailed
from invoice_extractor.models import RawInvoice, Status, ValidationResult
from invoice_extractor.profiles.base import InvoiceProfile
from invoice_extractor.tower_csv import TowerRow, format_cost, format_money

TOTALS_TOLERANCE = Decimal("0.05")
# Tower rounds its invoice total to cents, so the CSV's inc-GST total must be within half a cent.
TOWER_TOTAL_TOLERANCE = Decimal("0.005")
# quantity x unit price vs. printed line total: allows the supplier's rounding to cents.
LINE_PRICE_TOLERANCE = Decimal("0.01")
GTIN_LENGTHS: tuple[int, ...] = (8, 12, 13, 14)  # EAN-8, UPC-A, EAN-13, GTIN-14
GTIN_MODULUS = 10
GTIN_ODD_POSITION_WEIGHT = 3  # weight for every second digit counting left from the check digit
# Punctuation that can stick to a value in PDF text, e.g. "(2000000000015)" or "$5.280".
TOKEN_PUNCTUATION = "()[]$,;:*#"

CHECK_TOTALS = "Totals match invoice"
CHECK_VALUES_IN_TEXT = "Values found in PDF"
CHECK_BARCODES = "Barcode check digits"
CHECK_REQUIRED = "Required fields"
CHECK_DUPLICATES = "Duplicate lines"
CHECK_INVOICE_TYPE = "Invoice type"
CHECK_NOTES = "Supplier notes"
CHECK_UNSHIPPED = "Lines not supplied"
CHECK_CONVERSION = "Convert lines"
CHECK_BARCODES_PRESENT = "Barcodes for Tower"
CHECK_UNIT_PRICES = "Unit prices match line totals"
CHECK_CSV_TOTALS = "CSV adds up for Tower"
CHECK_ROUNDING = "Rounding adjustment"


# ---------------------------------------------------------------------------------------------
# 1. Totals
# ---------------------------------------------------------------------------------------------


def sum_printed_amounts(amount_texts: list[str], field_name: str) -> Decimal | None:
    """Add up printed amounts. Returns None if any of them is blank (so the sum is unknown)."""
    values: list[Decimal] = []
    for amount_text in amount_texts:
        if is_blank(amount_text):
            return None
        values.append(parse_decimal(amount_text, field_name))
    return sum_decimals(values)


def compare_total(label: str, calculated: Decimal, printed: Decimal) -> tuple[bool, str]:
    """Compare one total. Returns (within tolerance, human-readable detail line)."""
    difference = abs(calculated - printed)
    within_tolerance = difference <= TOTALS_TOLERANCE
    detail = (
        f"{label}: lines add up to ${format_money(calculated)}, invoice says "
        f"${format_money(printed)} (difference ${format_money(difference)})"
    )
    return within_tolerance, detail


def check_totals(raw: RawInvoice, profile: InvoiceProfile) -> ValidationResult:
    """The sum of line totals (plus charges) must match the printed invoice total within $0.05."""
    try:
        ex_gst_texts = [line.line_total_ex_gst for line in raw.lines]
        ex_gst_texts.extend(charge.total_ex_gst for charge in raw.charges)
        inc_gst_texts = [line.line_total_inc_gst for line in raw.lines]
        inc_gst_texts.extend(charge.total_inc_gst for charge in raw.charges)

        calculated_ex = sum_printed_amounts(ex_gst_texts, "line total ex GST")
        calculated_inc = sum_printed_amounts(inc_gst_texts, "line total inc GST")
        printed_ex = profile.printed_total_ex_gst(raw)
        printed_inc = profile.printed_total_inc_gst(raw)
    except ValidationFailed as error:
        return ValidationResult(CHECK_TOTALS, Status.FAIL, str(error))

    comparisons: list[tuple[str, Decimal, Decimal]] = []
    if calculated_ex is not None and printed_ex is not None:
        comparisons.append(("Ex GST", calculated_ex, printed_ex))
    if calculated_inc is not None and printed_inc is not None:
        comparisons.append(("Inc GST", calculated_inc, printed_inc))

    if not comparisons:
        return ValidationResult(
            CHECK_TOTALS,
            Status.FAIL,
            "Could not find the invoice total to check the lines against.",
        )

    details: list[str] = []
    all_match = True
    for label, calculated, printed in comparisons:
        matches, detail = compare_total(label, calculated, printed)
        details.append(detail)
        if not matches:
            all_match = False

    if all_match:
        return ValidationResult(
            CHECK_TOTALS, Status.PASS, "Line totals match the invoice total.", tuple(details)
        )
    return ValidationResult(
        CHECK_TOTALS,
        Status.FAIL,
        "Line totals do NOT match the invoice total. A line may be missing or misread.",
        tuple(details),
    )


def check_csv_totals(
    raw: RawInvoice, rows: list[TowerRow], profile: InvoiceProfile
) -> ValidationResult:
    """What Tower will read from the CSV must add up to the printed invoice, for every supplier.

    Uses the rounded values actually written (4 dp unit costs): quantity x Cost Ex GST plus
    fees must equal the printed ex-GST total, and quantity x Cost Inc GST plus fees the
    inc-GST total, within $0.05. Catches a unit cost, pack size or split worked out wrongly,
    which the printed line totals alone cannot.
    """
    if not rows:
        return ValidationResult(CHECK_CSV_TOTALS, Status.FAIL, "There are no lines to import.")
    missing = [f"{row.item_code}  {row.description}" for row in rows if row.cost_ex_gst is None]
    if missing:
        return ValidationResult(
            CHECK_CSV_TOTALS,
            Status.FAIL,
            "Some lines have no cost ex GST, so Tower would get their cost wrong.",
            tuple(missing),
        )
    try:
        fees_ex = sum_printed_amounts(
            [charge.total_ex_gst for charge in raw.charges], "charge ex GST"
        )
        fees_inc = sum_printed_amounts(
            [charge.total_inc_gst for charge in raw.charges], "charge inc GST"
        )
        printed_ex = profile.printed_total_ex_gst(raw)
        printed_inc = profile.printed_total_inc_gst(raw)
    except ValidationFailed as error:
        return ValidationResult(CHECK_CSV_TOTALS, Status.FAIL, str(error))

    comparisons: list[tuple[str, Decimal, Decimal]] = []
    if printed_ex is not None and fees_ex is not None:
        csv_ex = sum_decimals(
            [row.quantity * Decimal(format_cost(row.cost_ex_gst)) for row in rows]  # type: ignore[arg-type]
        )
        comparisons.append(("Ex GST", csv_ex + fees_ex, printed_ex))
    if printed_inc is not None and fees_inc is not None:
        csv_inc = sum_decimals(
            [row.quantity * Decimal(format_cost(row.cost_inc_gst)) for row in rows]
        )
        comparisons.append(("Inc GST", csv_inc + fees_inc, printed_inc))
    if not comparisons:
        return ValidationResult(
            CHECK_CSV_TOTALS,
            Status.FAIL,
            "Could not find the invoice total to check the CSV against.",
        )

    details: list[str] = []
    all_match = True
    for label, calculated, printed in comparisons:
        matches, detail = compare_total(label, calculated, printed)
        if label == "Inc GST":
            # What Tower shows as Invoice Total (Inc. GST): must round to the printed cents.
            matches = abs(calculated - printed) < TOWER_TOTAL_TOLERANCE
        details.append(detail.replace("lines add up", "CSV adds up"))
        all_match = all_match and matches
    if all_match:
        return ValidationResult(
            CHECK_CSV_TOTALS,
            Status.PASS,
            "Quantity x unit cost in the CSV adds up to the invoice total.",
            tuple(details),
        )
    return ValidationResult(
        CHECK_CSV_TOTALS,
        Status.FAIL,
        "The CSV does NOT add up to the invoice total, so Tower's total would be wrong. "
        "A unit cost or pack size was worked out wrongly.",
        tuple(details),
    )


# ---------------------------------------------------------------------------------------------
# 2. Anti-hallucination
# ---------------------------------------------------------------------------------------------


def word_set(text: str) -> set[str]:
    """Every whitespace-separated word, with and without surrounding punctuation."""
    words: set[str] = set()
    for word in text.split():
        words.add(word)
        words.add(word.strip(TOKEN_PUNCTUATION))
    return words


def words_per_text_line(pdf_text: str) -> list[set[str]]:
    """The word set of each non-blank line of the PDF text."""
    line_words: list[set[str]] = []
    for text_line in pdf_text.splitlines():
        words = word_set(text_line)
        if words:
            line_words.append(words)
    return line_words


def find_value_problems(
    line_number: int, values: list[tuple[str, str]], line_words: list[set[str]]
) -> list[str]:
    """Check that a line's values all appear together on one line of the PDF text.

    The first non-blank value (normally the item code) picks the candidate PDF lines. The rest
    must appear on one of those same lines, so a quantity of "2" cannot be "found" in
    "Page 1 of 2" somewhere else on the page.
    """
    present_values: list[tuple[str, str]] = []
    for field_name, value in values:
        if not is_blank(value):
            present_values.append((field_name, value))
    if not present_values:
        return []

    anchor_name, anchor_value = present_values[0]
    candidate_lines: list[set[str]] = []
    for words in line_words:
        if anchor_value in words:
            candidate_lines.append(words)
    if not candidate_lines:
        return [f"Line {line_number}: {anchor_name} '{anchor_value}' is not in the PDF"]

    problems: list[str] = []
    for field_name, value in present_values[1:]:
        found_on_same_line = False
        for words in candidate_lines:
            if value in words:
                found_on_same_line = True
                break
        if not found_on_same_line:
            problems.append(
                f"Line {line_number}: {field_name} '{value}' is not on the same PDF line as "
                f"{anchor_name} '{anchor_value}'"
            )
    return problems


def check_values_in_text(raw: RawInvoice, pdf_text: str) -> ValidationResult:
    """Every item code, barcode and quantity the LLM returned must appear in the PDF text."""
    line_words = words_per_text_line(pdf_text)
    missing: list[str] = []
    for line_number, line in enumerate(raw.lines, start=1):
        values_to_find = [
            ("item code", line.item_code),
            ("barcode", line.barcode),
            ("quantity", line.quantity),
            ("unit price", line.unit_price_ex_gst),
        ]
        missing.extend(find_value_problems(line_number, values_to_find, line_words))

    if missing:
        return ValidationResult(
            CHECK_VALUES_IN_TEXT,
            Status.FAIL,
            "Some values were not found in the PDF. DeepSeek may have misread or invented them.",
            tuple(missing),
        )
    return ValidationResult(
        CHECK_VALUES_IN_TEXT,
        Status.PASS,
        "Every item code, barcode and quantity appears in the PDF.",
    )


def line_price_problem(line_number: int, quantity: Decimal, price: Decimal, total: Decimal) -> str:
    """Detail line for a unit price that does not agree with the line total."""
    return (
        f"Line {line_number}: {quantity} x ${price} = ${format_money(quantity * price)}, "
        f"but the line total is ${format_money(total)}"
    )


def check_unit_prices(raw: RawInvoice) -> ValidationResult:
    """Quantity x unit price must equal the printed ex-GST line total (within 1 cent).

    The Tower cost is worked out from the unit price, and the invoice-total check only covers
    line totals, so this is what catches a misread unit price.
    """
    problems: list[str] = []
    checked_count = 0
    try:
        for line_number, line in enumerate(raw.lines, start=1):
            if is_blank(line.unit_price_ex_gst) or is_blank(line.line_total_ex_gst):
                continue
            quantity = abs(parse_decimal(line.quantity, f"quantity on line {line_number}"))
            price = abs(parse_decimal(line.unit_price_ex_gst, f"unit price on line {line_number}"))
            total = abs(parse_decimal(line.line_total_ex_gst, f"line total on line {line_number}"))
            checked_count += 1
            if abs(quantity * price - total) > LINE_PRICE_TOLERANCE:
                problems.append(line_price_problem(line_number, quantity, price, total))
    except ValidationFailed as error:
        return ValidationResult(CHECK_UNIT_PRICES, Status.FAIL, str(error))

    if problems:
        return ValidationResult(
            CHECK_UNIT_PRICES,
            Status.FAIL,
            "Some unit prices do not agree with their line totals. A price may be misread.",
            tuple(problems),
        )
    if checked_count == 0:
        return ValidationResult(
            CHECK_UNIT_PRICES, Status.PASS, "No unit prices to check (costs use line totals)."
        )
    return ValidationResult(
        CHECK_UNIT_PRICES, Status.PASS, "Quantity x unit price matches every line total."
    )


# ---------------------------------------------------------------------------------------------
# 3. Barcodes
# ---------------------------------------------------------------------------------------------


def gtin_check_digit(digits_without_check: str) -> int:
    """GS1 check digit: weight 3,1,3,1... from the right, then round up to a multiple of 10."""
    total = 0
    for position_from_right, character in enumerate(reversed(digits_without_check)):
        weight = 1
        if position_from_right % 2 == 0:
            weight = GTIN_ODD_POSITION_WEIGHT
        total += int(character) * weight
    return (GTIN_MODULUS - total % GTIN_MODULUS) % GTIN_MODULUS


def is_valid_gtin(barcode: str) -> bool:
    """True for a correctly check-digited EAN-8, UPC-A, EAN-13 or GTIN-14."""
    if not barcode.isdigit():
        return False
    if len(barcode) not in GTIN_LENGTHS:
        return False
    expected = gtin_check_digit(barcode[:-1])
    return int(barcode[-1]) == expected


def check_barcodes(raw: RawInvoice, rows: list[TowerRow] | None = None) -> ValidationResult:
    """Every non-blank barcode must have a valid check digit.

    Covers barcodes printed on the invoice and barcodes filled in from a lookup file.
    """
    barcodes_to_check: list[tuple[str, str]] = []
    for line in raw.lines:
        barcodes_to_check.append((line.barcode, line.description))
    for row in rows or []:
        barcodes_to_check.append((row.barcode, row.description))

    invalid: list[str] = []
    for barcode, description in barcodes_to_check:
        if is_blank(barcode) or is_valid_gtin(barcode):
            continue
        detail = f"{barcode} ({description})"
        if detail not in invalid:
            invalid.append(detail)

    if invalid:
        return ValidationResult(
            CHECK_BARCODES,
            Status.WARN,
            "Some barcodes have a wrong check digit or length. Check them before importing.",
            tuple(invalid),
        )
    return ValidationResult(CHECK_BARCODES, Status.PASS, "All barcodes are valid.")


def check_barcodes_present(rows: list[TowerRow], profile: InvoiceProfile) -> ValidationResult:
    """When Tower arrives this supplier by barcode, every row must have one."""
    if not profile.requires_barcodes:
        return ValidationResult(
            CHECK_BARCODES_PRESENT, Status.PASS, "Tower does not need barcodes for this supplier."
        )

    missing: list[str] = []
    for row in rows:
        if is_blank(row.barcode):
            missing.append(f"{row.item_code}  {row.description}")

    if missing:
        return ValidationResult(
            CHECK_BARCODES_PRESENT,
            Status.FAIL,
            f"Tower needs a barcode for every {profile.display_name} item. Scan or type the "
            "missing barcodes below (or on the Barcodes page), then convert again.",
            tuple(missing),
        )
    return ValidationResult(CHECK_BARCODES_PRESENT, Status.PASS, "Every row has a barcode.")


# ---------------------------------------------------------------------------------------------
# 4. Required fields
# ---------------------------------------------------------------------------------------------


def check_required_fields(raw: RawInvoice, rows: list[TowerRow]) -> ValidationResult:
    """Invoice number, invoice date, at least one row, and a description, qty and cost on each."""
    problems: list[str] = []
    if is_blank(raw.invoice_number):
        problems.append("Invoice number is missing")
    if is_blank(raw.invoice_date):
        problems.append("Invoice date is missing")
    if not rows:
        problems.append("No stock lines to import")

    for row_number, row in enumerate(rows, start=1):
        if is_blank(row.description):
            problems.append(f"Row {row_number} ({row.item_code}): description is missing")
        if row.quantity == ZERO:
            problems.append(f"Row {row_number} ({row.item_code}): quantity is zero")
        if row.cost_inc_gst is None:
            problems.append(f"Row {row_number} ({row.item_code}): cost is missing")

    if problems:
        return ValidationResult(
            CHECK_REQUIRED, Status.FAIL, "Some required information is missing.", tuple(problems)
        )
    return ValidationResult(CHECK_REQUIRED, Status.PASS, "All required fields are present.")


# ---------------------------------------------------------------------------------------------
# 5. Duplicates
# ---------------------------------------------------------------------------------------------


def rows_look_duplicated(first: TowerRow, second: TowerRow) -> bool:
    """Same item code, quantity and cost."""
    return (
        first.item_code == second.item_code
        and first.quantity == second.quantity
        and first.cost_inc_gst == second.cost_inc_gst
    )


def check_duplicate_rows(rows: list[TowerRow]) -> ValidationResult:
    """Warn when two adjacent rows are identical. Often a page break was read twice."""
    duplicates: list[str] = []
    for index in range(1, len(rows)):
        previous_row = rows[index - 1]
        current_row = rows[index]
        if rows_look_duplicated(previous_row, current_row):
            duplicates.append(
                f"Rows {index} and {index + 1}: {current_row.item_code} {current_row.description}"
            )

    if duplicates:
        return ValidationResult(
            CHECK_DUPLICATES,
            Status.WARN,
            "Some lines appear twice in a row. Check the invoice really lists them twice.",
            tuple(duplicates),
        )
    return ValidationResult(CHECK_DUPLICATES, Status.PASS, "No repeated lines.")


# ---------------------------------------------------------------------------------------------
# 6. Invoice type
# ---------------------------------------------------------------------------------------------


def check_invoice_type(profile: InvoiceProfile, pdf_text: str) -> ValidationResult:
    """Warn if the PDF does not look like it came from the selected supplier."""
    if profile.looks_like(pdf_text):
        return ValidationResult(
            CHECK_INVOICE_TYPE, Status.PASS, f"Looks like a {profile.display_name} invoice."
        )
    return ValidationResult(
        CHECK_INVOICE_TYPE,
        Status.WARN,
        f"This PDF does not look like a {profile.display_name} invoice. "
        "Check the invoice type you picked.",
    )


# ---------------------------------------------------------------------------------------------
# Extra information for the person importing (never blocks)
# ---------------------------------------------------------------------------------------------


def check_line_notes(raw: RawInvoice) -> ValidationResult:
    """Show remarks the supplier printed under items, e.g. a different outer size."""
    notes: list[str] = []
    for line in raw.lines:
        if not is_blank(line.note):
            notes.append(f"{line.item_code} {line.description}: {line.note}")

    if notes:
        return ValidationResult(
            CHECK_NOTES, Status.WARN, "The supplier printed notes on some lines.", tuple(notes)
        )
    return ValidationResult(CHECK_NOTES, Status.PASS, "No supplier notes.")


def quantity_is_zero(quantity_text: str) -> bool:
    """True when the printed quantity is a valid number equal to zero."""
    try:
        return parse_decimal(quantity_text, "quantity") == ZERO
    except ValidationFailed:
        return False


def check_unshipped_lines(raw: RawInvoice) -> ValidationResult:
    """List lines with a zero quantity. They are left out of the CSV because nothing arrived."""
    unshipped: list[str] = []
    for line in raw.lines:
        if quantity_is_zero(line.quantity):
            unshipped.append(f"{line.item_code} {line.description}")

    if unshipped:
        return ValidationResult(
            CHECK_UNSHIPPED,
            Status.WARN,
            "These lines were not supplied (zero quantity) and are left out of the CSV.",
            tuple(unshipped),
        )
    return ValidationResult(CHECK_UNSHIPPED, Status.PASS, "Every line was supplied.")


def rounding_adjusted(changes: list[str]) -> ValidationResult:
    """Lists unit costs nudged by a fraction of a cent so Tower's total is exact."""
    return ValidationResult(
        CHECK_ROUNDING,
        Status.PASS,
        "Unit costs were nudged by a fraction of a cent so Tower's total matches exactly.",
        tuple(changes),
    )


def conversion_failed(message: str) -> ValidationResult:
    """Result used when the profile could not turn the copied data into rows."""
    return ValidationResult(CHECK_CONVERSION, Status.FAIL, message)


def run_all_checks(
    raw: RawInvoice,
    rows: list[TowerRow],
    pdf_text: str,
    profile: InvoiceProfile,
) -> list[ValidationResult]:
    """Run every check in a fixed order."""
    return [
        check_totals(raw, profile),
        check_csv_totals(raw, rows, profile),
        check_unit_prices(raw),
        check_values_in_text(raw, pdf_text),
        check_barcodes(raw, rows),
        check_barcodes_present(rows, profile),
        check_required_fields(raw, rows),
        check_duplicate_rows(rows),
        check_invoice_type(profile, pdf_text),
        check_line_notes(raw),
        check_unshipped_lines(raw),
    ]
