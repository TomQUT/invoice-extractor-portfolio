"""Rounding adjustment: Tower's total lands exactly on the printed total."""

from __future__ import annotations

import datetime
from decimal import Decimal

from invoice_extractor.rounding import balance_to_printed_total, tower_lines_total, written_cost
from invoice_extractor.tower_csv import InvoiceTotals, TowerRow


def row(code: str, quantity: str, cost: str) -> TowerRow:
    return TowerRow(
        invoice_date=datetime.date(2026, 9, 15),
        invoice_number="1",
        item_code=code,
        description=f"ITEM {code}",
        quantity=Decimal(quantity),
        cost_inc_gst=Decimal(cost),
        rrp=None,
        barcode="",
    )


def tower_total(rows: list[TowerRow], freight: str = "0") -> Decimal:
    costs = [written_cost(item.cost_inc_gst) for item in rows]
    return (tower_lines_total(rows, costs) + Decimal(freight)).quantize(Decimal("0.01"))


def coke_like_rows() -> list[TowerRow]:
    # Case prices ex GST x 1.1 / units: each 4 dp cost is a hair above the exact figure.
    return [
        row("1", "24", str(Decimal("60.82") * Decimal("1.1") / 24)),  # 2.787583.. -> 2.7876
        row("2", "24", str(Decimal("60.82") * Decimal("1.1") / 24)),
        row("3", "24", str(Decimal("60.82") * Decimal("1.1") / 24)),
        row("4", "12", str(Decimal("32.82") * Decimal("1.1") / 12)),  # 3.0085
    ]


def test_already_exact_is_left_alone() -> None:
    rows = [row("1", "10", "2.5000")]
    adjusted, changes = balance_to_printed_total(rows, InvoiceTotals(Decimal(0), None, Decimal(25)))
    assert adjusted == rows
    assert changes == []


def test_a_cent_of_rounding_is_absorbed_by_the_biggest_quantity() -> None:
    case_cost = str(Decimal("60.82") * Decimal("1.1") / 24)  # 2.787583.. written as 2.7876
    rows = [row(str(number), "24", case_cost) for number in range(19)]
    rows.append(row("big", "48", case_cost))
    printed = Decimal("1404.94")  # the supplier: 21 cases x 66.902 = 1404.942
    assert tower_total(rows) == Decimal("1404.95")  # 1c over, as Tower would show

    adjusted, changes = balance_to_printed_total(rows, InvoiceTotals(Decimal(0), None, printed))
    assert tower_total(adjusted) == printed
    assert [change.item_code for change in changes] == ["big"]  # the largest quantity
    assert (changes[0].old_cost, changes[0].new_cost) == ("2.7876", "2.7874")


def test_freight_is_part_of_the_total() -> None:
    rows = [row("1", "12", "2.4900"), row("2", "40", "0.9900")]
    printed = Decimal("73.48")  # 29.88 + 39.60 = 69.48, + 3.62 surcharge = 73.10 ... off by 0.38
    adjusted, changes = balance_to_printed_total(
        rows, InvoiceTotals(Decimal("3.62"), None, printed)
    )
    assert changes == []  # 38c is not rounding: left alone for the check to block
    assert adjusted == rows

    printed = Decimal("73.11")
    adjusted, changes = balance_to_printed_total(
        rows, InvoiceTotals(Decimal("3.62"), None, printed)
    )
    assert tower_total(adjusted, "3.62") == printed
    assert len(changes) == 1


def test_credits_and_missing_totals_are_handled() -> None:
    rows = [row("1", "-24", "2.787583"), row("2", "-12", "3.0085")]
    printed = Decimal("-103.00")  # exact would be -66.902 - 36.102 = -103.004
    adjusted, _ = balance_to_printed_total(rows, InvoiceTotals(Decimal(0), None, printed))
    assert tower_total(adjusted) == printed
    assert balance_to_printed_total(rows, None) == (rows, [])
    assert balance_to_printed_total(rows, InvoiceTotals()) == (rows, [])
