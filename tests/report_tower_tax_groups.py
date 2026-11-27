"""List the products whose Tax Group in Tower doesn't match what the supplier's invoice charges.

The invoice is the source of truth: if Coca-Cola or Campbell's charge GST on a product, Tower must
have it in the "GST" Tax Group, and if they don't, "GST Free". Tower's Tax Groups come from the
snapshot tests/fixtures/tower_tax_groups.json (refresh it from a Tower export with
tests/make_tower_tax_groups.py after changing products in Tower).

    python tests/report_tower_tax_groups.py      prints the list; exits 1 if Tower needs changes

GitHub Actions shows this list on every run, without stopping the app from being built.
"""

from __future__ import annotations

import csv
import io
import json
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from tests.test_real_invoices import REAL_CASES, convert_case, starting_lookups  # noqa: E402

TAX_GROUPS_FILE = PROJECT_DIR / "tests" / "fixtures" / "tower_tax_groups.json"
# CSV column positions (0-based)
DESCRIPTION, COST_PRICE, BARCODE, COST_EX_GST = 3, 5, 7, 8


@dataclass(frozen=True)
class Mismatch:
    barcode: str
    tower_name: str
    tower_tax_group: str
    invoice_tax_group: str
    invoice: str


def tower_tax_groups() -> dict[str, dict[str, str]]:
    return json.loads(TAX_GROUPS_FILE.read_text(encoding="utf-8"))


def tax_group_mismatches() -> list[Mismatch]:
    """One entry per product whose Tower Tax Group differs from the invoice, across all invoices."""
    tower = tower_tax_groups()
    lookups = starting_lookups()
    found: dict[str, Mismatch] = {}
    for case in REAL_CASES:
        result = convert_case(case, lookups)
        records = list(csv.reader(io.StringIO(result.csv_bytes.decode("utf-8"), newline="")))
        for record in records[1:]:
            charged = Decimal(record[COST_PRICE]) > Decimal(record[COST_EX_GST])
            invoice_group = "GST" if charged else "GST Free"
            product = tower.get(record[BARCODE])
            tower_group = product["tax_group"] if product else "not in Tower"
            if tower_group != invoice_group and record[BARCODE] not in found:
                found[record[BARCODE]] = Mismatch(
                    barcode=record[BARCODE],
                    tower_name=product["tower_name"] if product else record[DESCRIPTION],
                    tower_tax_group=tower_group,
                    invoice_tax_group=invoice_group,
                    invoice=case.stem,
                )
    return sorted(found.values(), key=lambda mismatch: mismatch.tower_name)


def report(mismatches: list[Mismatch]) -> str:
    if not mismatches:
        return "### Tower Tax Groups\n\nEvery product's Tax Group in Tower matches the invoices.\n"
    lines = [
        "### Tower Tax Groups to change",
        "",
        "The invoices are the source of truth. In Tower: **Stock** -> **Stock Screen** -> "
        "magnifying glass (**Find Stock**) -> the product -> **Tax Group** -> **Save**.",
        "",
        "| Find Stock (search for) | Barcode | Tower has | Set Tax Group to |",
        "|---|---|---|---|",
    ]
    for mismatch in mismatches:
        lines.append(
            f"| {mismatch.tower_name} | {mismatch.barcode} | {mismatch.tower_tax_group} "
            f"| **{mismatch.invoice_tax_group}** |"
        )
    lines += [
        "",
        "Then export Tower's stock listing and run "
        "`python tests/make_tower_tax_groups.py <export.csv>` so this list clears.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    mismatches = tax_group_mismatches()
    sys.stdout.write(report(mismatches))
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
