"""Generate the FAKE Distributors-style invoice PDF used by the tests.

Every product, barcode, price, name and address here is invented. Barcodes use the GS1
in-store prefix (20-29), so they cannot match a real product. The layout imitates the real
supplier's PDF (see docs/distributors-layout.md): repeated page header, two-line column
header, optional Promo/Levy columns, a short-shipped line, a wrapped description, a note line,
a handling fee and a letter-spaced footer.

Run:  python tests/make_fixture.py
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "fake_distributors_invoice.pdf"
FONT_NAME = "Courier"
FONT_SIZE = 7
LINE_HEIGHT = 10
LEFT_MARGIN = 24
TOP_MARGIN = 40
PAGE_COUNT = 2

HEADER_LINES = [
    "                 The Distributors Brisbane Pty Ltd",
    "                 ABN: 00 000 000 000            Phone: 07 0000 0000",
    "                 1 Example Street, Testville. QLD 4000   orders@example.com",
    "",
    "  Deliver To Account: 10001    Charge To Account: 10001                      Tax Invoice",
    "  TEST SHOP                    TEST SHOP",
    "  1 Sample Road                1 Sample Road                      Document No: 9900123",
    "                                                                  Page: {page} of {pages}",
    "  TESTVILLE QLD 4000           TESTVILLE QLD 4000          Transaction Date: 5 Mar 2026",
    "                                                               Payment Due: 19 Mar 2026",
    "                                          Please Reference Your Order Number: 12345",
    "",
    "                 Qty   Qty                                Units per         Price"
    "            Price  Ext Cost  Ext Cost",
    "  Item Description Shipped Short Barcode Item Code RRP Sold As Outer GST Promo ex Levy"
    " Levy inc Levy inc Levy GST $ inc GST",
]

PAGE_ONE_BODY = [
    "                   OFFICE HOURS: 8.30-4pm Mon-Fri. (fake notice block)",
    "  (Inzant PO#012345)",
    "  FAKE CHOC BAR 50G (24) 1.000 2000000000015 01234 3.00 OUTER 24 10.00"
    "     36.000        36.000 36.00  3.60 39.60",
    "  FAKE GUMMY BEARS 1KG 2.000 2000000000022 05001 19.95 UNIT 6 10.00"
    "        9.500         9.500 19.00  1.90 20.90",
    "  FAKE MINTS 40G (12) 1.000 2000000000039 06010 4.50 OUTER 12 10.00 $2.000"
    " 26.214        26.214 26.21  2.62 28.83",
    "  FAKE SPRING WATER 600ML (24) 1.000     71999  0.00 OUTER 24 0.00"
    "        12.000  2.400 14.400 14.40  0.00 14.40",
    "  FAKE LICORICE 200G (12) 0.000 1.000 2000000000053 07777 OUT OF STOCK OUTER 12 10.00"
    " 30.000 30.000 0.00 0.00 0.00",
    "  FAKE TRAVEL PACK TOOTHBRUSH 3.000 2000000000060 81001 0.00 UNIT 6 10.00"
    "      5.000         5.000 15.00  1.50 16.50",
    "  PASTE & FLOSS 20ML",
]

PAGE_TWO_BODY = [
    "  FAKE ENERGY DRINK 250ML (24) 1.000 2000000000077 38999 4.50 OUTER 24 10.00"
    "  48.000  3.600 51.600 51.60  5.16 56.76",
    "  PRICE RISE - 01/03/26",
    "  FAKE GUM 14G (30) 1.000     20000011 06999 1.20 OUTER 30 10.00"
    "            21.000        21.000 21.00  2.10 23.10",
    "  FAKE FRUIT ROLL, STRAWBERRY (40) 1.000 020000000084 26999 1.80 OUTER 40 10.00"
    "   36.000        36.000 36.00  3.60 39.60",
    "  Service Handling Fee                                                       9.00  0.90  9.90",
    "  *****************************************************************",
    "  Current Zone Summary",
    "  CONFECTIONERY      3 ctns   weight 1.00000",
    "  *****************************************************************",
    "  B a t c h N o : 1   Q t y S h i p p e d : 13.000     N e t A m o u n t B e f o r e"
    " L e v y 225.81",
    "                                                       L e v y A m o u n t 2.40",
    "                                                       N o n T a x a b l e A m o u n t 14.40",
    "                                                       T a x a b l e A m o u n t 213.81",
    "  A c c o u n t B a l a n c e : 999.99                 G S T 21.38",
    "                                                       T o t a l I n c G S T 249.59",
]


def draw_lines(pdf: canvas.Canvas, lines: list[str], start_y: float) -> float:
    """Draw each line in a monospaced font and return the next free y position."""
    y = start_y
    for line in lines:
        pdf.drawString(LEFT_MARGIN, y, line)
        y -= LINE_HEIGHT
    return y


def build_fixture(path: Path = FIXTURE_PATH) -> Path:
    """Write the two-page fake invoice and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # invariant=1 removes timestamps so the file is byte-identical every time it is generated.
    pdf = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    page_height = A4[1]
    bodies = [PAGE_ONE_BODY, PAGE_TWO_BODY]

    for page_number, body in enumerate(bodies, start=1):
        pdf.setFont(FONT_NAME, FONT_SIZE)
        header = []
        for line in HEADER_LINES:
            header.append(line.format(page=page_number, pages=PAGE_COUNT))
        next_y = draw_lines(pdf, header, page_height - TOP_MARGIN)
        draw_lines(pdf, body, next_y - LINE_HEIGHT)
        pdf.showPage()

    pdf.save()
    return path


if __name__ == "__main__":
    print(f"Wrote {build_fixture()}")
