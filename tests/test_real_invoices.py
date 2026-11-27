"""Every real (anonymised) invoice converts, adds up in Tower to the cent and matches its CSV.

These are the checks that were done by hand while building the app: run each real Coca-Cola and
Campbell's invoice through the whole pipeline with the starting barcode lists, make sure nothing
blocks the CSV, that no product is missing a barcode, that Tower's own sum (quantity x
"Cost Price" + "Freight") lands exactly on the printed total, and that each product's Tax Group
in Tower (tests/fixtures/tower_tax_groups.json) follows the GST the supplier charges.
See tests/fixtures/real/README.md.
"""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from pathlib import Path

import pytest

from invoice_extractor.barcode_lookup import LookupEntry
from invoice_extractor.models import ConversionResult, Status
from invoice_extractor.pipeline import convert_text
from invoice_extractor.profiles import get_profile
from invoice_extractor.validation import CHECK_BARCODES_PRESENT, CHECK_CSV_TOTALS
from web.barcode_store import BarcodeStore
from web.database import SEED_FILE, make_engine, prepare_database

TESTS_DIR = Path(__file__).resolve().parent
REAL_DIR = TESTS_DIR / "fixtures" / "real"
GOLDEN_DIR = TESTS_DIR / "golden" / "real"
REAL_CASES = sorted(REAL_DIR.glob("*.txt"))
MINIMUM_CASES = {"coke": 10, "campbells": 9}
CENT = Decimal("0.01")

# CSV column positions (0-based), as mapped in the Tower template.
QUANTITY, COST_PRICE, BARCODE, FREIGHT, TOTAL_GST, TOTAL_INC_GST = 4, 5, 7, 9, 10, 11


def starting_lookups() -> dict[str, dict[str, LookupEntry]]:
    """The barcode lists a new shop database starts with (db/seed_barcodes.sql)."""
    engine = make_engine("sqlite://")
    prepare_database(engine, SEED_FILE)
    store = BarcodeStore(engine)
    return {supplier: store.lookup(supplier) for supplier in MINIMUM_CASES}


def convert_case(case: Path, lookups: dict[str, dict[str, LookupEntry]]) -> ConversionResult:
    profile = get_profile(case.stem.split("_")[0])
    text = case.read_text(encoding="utf-8")
    return convert_text(
        text, profile, profile.local_reader, source_name=case.name, lookup=lookups[profile.id]
    )


@pytest.fixture(scope="module")
def lookups() -> dict[str, dict[str, LookupEntry]]:
    return starting_lookups()


def csv_records(result: ConversionResult) -> list[list[str]]:
    return list(csv.reader(io.StringIO(result.csv_bytes.decode("utf-8"), newline="")))[1:]


def test_all_real_invoices_are_here() -> None:
    for supplier, minimum in MINIMUM_CASES.items():
        found = [case for case in REAL_CASES if case.stem.startswith(supplier + "_")]
        assert len(found) >= minimum, f"expected at least {minimum} {supplier} invoices"
    for case in REAL_CASES:
        assert (GOLDEN_DIR / f"{case.stem}.csv").exists(), f"no golden CSV for {case.name}"


@pytest.mark.parametrize("case", REAL_CASES, ids=lambda case: case.stem)
def test_real_invoice_converts_cleanly(case: Path, lookups) -> None:
    result = convert_case(case, lookups)
    assert not result.has_blocking_failure, [
        (check.name, check.message, check.details) for check in result.failed_checks
    ]
    statuses = {check.name: check.status for check in result.checks}
    assert statuses[CHECK_BARCODES_PRESENT] is Status.PASS, "a product has no barcode"
    assert statuses[CHECK_CSV_TOTALS] is Status.PASS


@pytest.mark.parametrize("case", REAL_CASES, ids=lambda case: case.stem)
def test_tower_total_matches_the_printed_total_exactly(case: Path, lookups) -> None:
    """Tower adds quantity x Cost Price (unrounded) plus Freight, then rounds to cents."""
    records = csv_records(convert_case(case, lookups))
    assert records
    lines = sum(Decimal(record[QUANTITY]) * Decimal(record[COST_PRICE]) for record in records)
    freight = Decimal(records[0][FREIGHT])
    printed_total = Decimal(records[0][TOTAL_INC_GST])
    assert (lines + freight).quantize(CENT) == printed_total
    assert all(record[BARCODE] for record in records), "every line needs a barcode for Tower"
    # The invoice totals are the same on every line (Tower reads them from Row/Value 2).
    assert {tuple(record[FREIGHT:]) for record in records} == {tuple(records[0][FREIGHT:])}


@pytest.mark.parametrize("case", REAL_CASES, ids=lambda case: case.stem)
def test_real_invoice_matches_its_golden_csv(case: Path, lookups) -> None:
    golden = GOLDEN_DIR / f"{case.stem}.csv"
    assert convert_case(case, lookups).csv_bytes == golden.read_bytes(), (
        f"{case.stem} output changed. If intended, run python tests/make_real_goldens.py "
        "and review the diff."
    )


COST_EX_GST = 8
GST_TOLERANCE = Decimal("0.02")  # suppliers round GST line by line


@pytest.mark.parametrize("case", REAL_CASES, ids=lambda case: case.stem)
def test_gst_in_the_csv_matches_the_printed_gst(case: Path, lookups) -> None:
    """Quantity x (Cost Price - Cost Ex GST), plus the GST in Freight, = the invoice's GST.

    Catches a line whose GST was worked out wrongly (e.g. charged on a GST-free product), the
    same comparison as Tower's "GST Total (calculated)" against the invoice.
    """
    records = csv_records(convert_case(case, lookups))
    lines_gst = sum(
        Decimal(record[QUANTITY]) * (Decimal(record[COST_PRICE]) - Decimal(record[COST_EX_GST]))
        for record in records
    )
    freight_gst = Decimal(records[0][FREIGHT]) / 11
    assert abs(lines_gst + freight_gst - Decimal(records[0][TOTAL_GST])) <= GST_TOLERANCE


TAX_GROUPS_FILE = TESTS_DIR / "fixtures" / "tower_tax_groups.json"


@pytest.fixture(scope="module")
def tower_tax_groups() -> dict[str, dict[str, str]]:
    return json.loads(TAX_GROUPS_FILE.read_text(encoding="utf-8"))


def test_every_starting_barcode_is_in_tower(tower_tax_groups) -> None:
    """A product Tower doesn't have can't be arrived by barcode."""
    lookups = starting_lookups()
    known = set(tower_tax_groups)
    missing = sorted(
        f"{supplier} {code} {entry.barcode}"
        for supplier, entries in lookups.items()
        for code, entry in entries.items()
        if entry.barcode and entry.barcode not in known
    )
    assert not missing, (
        "Not in Tower (add them in Tower, then refresh with "
        f"python tests/make_tower_tax_groups.py <Tower export>): {missing}"
    )


@pytest.mark.parametrize("case", REAL_CASES, ids=lambda case: case.stem)
def test_tower_tax_groups_match_what_the_supplier_charges(
    case: Path, lookups, tower_tax_groups
) -> None:
    """Each product's Tax Group in Tower must follow the supplier: GST charged -> "GST".

    A mismatch makes Tower's "GST Total (calculated)" differ from the invoice, and the product
    charges the wrong GST at the till. Fix it in Tower (Stock -> Stock Screen -> Tax Group), then
    refresh tests/fixtures/tower_tax_groups.json from a new Tower export.
    """
    wrong = []
    for record in csv_records(convert_case(case, lookups)):
        supplier_charges_gst = Decimal(record[COST_PRICE]) > Decimal(record[COST_EX_GST])
        expected = "GST" if supplier_charges_gst else "GST Free"
        tower = tower_tax_groups.get(record[BARCODE], {})
        if tower.get("tax_group") != expected:
            wrong.append(
                f"{tower.get('tower_name', record[3])} ({record[BARCODE]}): Tower has "
                f"{tower.get('tax_group', 'no product')}, supplier charges {expected}"
            )
    assert not wrong, "Change the Tax Group in Tower: " + "; ".join(wrong)
