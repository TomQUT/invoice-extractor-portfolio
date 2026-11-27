"""Regenerate tests/golden/real/*.csv from tests/fixtures/real/*.txt.

Run after an intentional change to the CSV output, then review the diff:

    python tests/make_real_goldens.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from tests.test_real_invoices import (  # noqa: E402
    GOLDEN_DIR,
    REAL_CASES,
    convert_case,
    starting_lookups,
)


def main() -> None:
    lookups = starting_lookups()
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    for case in REAL_CASES:
        result = convert_case(case, lookups)
        (GOLDEN_DIR / f"{case.stem}.csv").write_bytes(result.csv_bytes)
        print(f"{case.stem}: {len(result.rows)} rows")


if __name__ == "__main__":
    main()
