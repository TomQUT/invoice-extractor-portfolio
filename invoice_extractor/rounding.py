"""Make Tower's invoice total land exactly on the printed total.

Unit costs are written with 4 decimal places, e.g. a $60.82 case of 24 (ex GST) is
60.82 x 1.1 / 24 = 2.787583... per can, written as 2.7876. Tower multiplies the written cost
by the quantity and adds the lines up (unrounded) plus Freight, then rounds the total to cents.
The fractions of a cent on each line can add up to a 1c difference from the printed total.

To make it exact, the unit cost of the line with the largest quantity is nudged by 0.0001 at a
time (then the next largest, if needed) until quantity x cost + freight is within half a cent of
the printed total. Each change is a fraction of a cent per unit. Differences bigger than a few
cents are never adjusted: they mean something was misread, and the "CSV adds up for Tower"
check blocks the CSV instead.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from invoice_extractor.tower_csv import COST_QUANTUM, InvoiceTotals, TowerRow, format_cost

HALF_CENT = Decimal("0.005")
# Only rounding is fixed here; a bigger gap is a real problem and must stay visible.
MAX_ADJUSTMENT = Decimal("0.05")


@dataclass(frozen=True)
class CostAdjustment:
    """One unit cost the rounding adjustment changed."""

    item_code: str
    description: str
    old_cost: str
    new_cost: str

    def describe(self) -> str:
        return f"{self.item_code} {self.description}: {self.old_cost} -> {self.new_cost}"


def written_cost(value: Decimal) -> Decimal:
    """The unit cost exactly as the CSV writes it (4 dp, half-up)."""
    return Decimal(format_cost(value))


def tower_lines_total(rows: list[TowerRow], costs: list[Decimal]) -> Decimal:
    """What Tower adds up: quantity x written unit cost, unrounded."""
    total = Decimal(0)
    for row, cost in zip(rows, costs, strict=True):
        total += row.quantity * cost
    return total


def balance_to_printed_total(
    rows: list[TowerRow], totals: InvoiceTotals | None
) -> tuple[list[TowerRow], list[CostAdjustment]]:
    """Return rows whose written costs add up to the printed total, and what was changed.

    Rows come back unchanged when there is no printed total, when they already round to it, or
    when the gap is too big to be rounding.
    """
    if not rows or totals is None or totals.total_inc_gst is None:
        return rows, []
    target = totals.total_inc_gst - (totals.freight_inc_gst or Decimal(0))
    costs = [written_cost(row.cost_inc_gst) for row in rows]
    difference = target - tower_lines_total(rows, costs)
    if abs(difference) < HALF_CENT or abs(difference) > MAX_ADJUSTMENT:
        return rows, []

    by_quantity = sorted(range(len(rows)), key=lambda index: -abs(rows[index].quantity))
    for index in by_quantity:
        quantity = rows[index].quantity
        if quantity == 0:
            continue
        steps = (difference / (quantity * COST_QUANTUM)).to_integral_value(rounding=ROUND_HALF_UP)
        if steps == 0:
            continue
        new_cost = costs[index] + steps * COST_QUANTUM
        if new_cost <= 0:
            continue
        costs[index] = new_cost
        difference = target - tower_lines_total(rows, costs)
        if abs(difference) < HALF_CENT:
            break

    if abs(difference) >= HALF_CENT:
        return rows, []  # couldn't make it exact; leave the costs as worked out

    adjusted: list[TowerRow] = []
    changes: list[CostAdjustment] = []
    for row, cost in zip(rows, costs, strict=True):
        if cost != written_cost(row.cost_inc_gst):
            changes.append(
                CostAdjustment(
                    row.item_code, row.description, format_cost(row.cost_inc_gst), str(cost)
                )
            )
            row = dataclasses.replace(row, cost_inc_gst=cost)
        adjusted.append(row)
    return adjusted, changes
