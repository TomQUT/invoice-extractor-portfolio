# The Distributors Brisbane: invoice layout notes

These notes come from studying 21 exported PDF tax invoices (19 unique document
numbers; two were downloaded twice) with `pdfplumber.extract_text(layout=True)`.
They describe the **structure only**. No real invoice lines, prices, customer
details or account numbers are reproduced here.

## Document

- Text-based PDF (no OCR needed), A4 portrait, 1 to 3 pages.
- Title on every page: `Tax Invoice`. No credit notes were in the sample set
  (see "Credits" below).
- Many labels are **letter-spaced** in the extracted text, e.g.
  `D o c u m e n t N o :` and `T r a n s a c t i o n D a t e :`. Anything that
  searches for labels must ignore spaces.
- A vertical sidebar (company logo text) comes out as reversed junk words on the
  left of each page. Ignore it.

## Header (repeated on every page)

| Field | Label in PDF | Format |
|---|---|---|
| Supplier | `The Distributors Brisbane Pty Ltd`, ABN, phone, `distbris.com.au` e-mails, website | text |
| Invoice number | `Document No:` (letter-spaced) | 7 digits; also printed letter-spaced at the top right |
| Invoice date | `Transaction Date:` (letter-spaced) | `D Mon YYYY`, e.g. `2 Sep 2026` |
| Payment due | `Payment Due:` | same date format |
| Customer order no. | `Please Reference Your Order Number:` | digits |
| Account | `Deliver To Account:` / `Charge To Account:` | digits |
| Page | `Page: n of m` | |

Each page repeats the full header and the two-line column header, so a
multi-page table has to be stitched back together, skipping the repeats.

## Line-item table

Two header rows give these columns, left to right:

| # | Column | Notes |
|---|---|---|
| 1 | Item Description | max ~30 chars, so it is often cut off mid-word |
| 2 | Qty Shipped | always 3 dp, e.g. `2.000` |
| 3 | Qty Short | **only printed when non-zero** (then Qty Shipped is `0.000`) |
| 4 | Barcode | EAN-13 / EAN-8 / UPC-A; **sometimes missing** (house items) |
| 5 | Item Code | supplier stock code, 4 or 5 digits, **keeps leading zeros** |
| 6 | RRP | per single retail unit, 2 dp; `0.00` = no RRP. Replaced by a status word (`OUT OF STOCK`, `SUPPLIER LATE`, `Deleted`) when nothing shipped |
| 7 | Sold As | `UNIT` or `OUTER` |
| 8 | Units per Outer | integer |
| 9 | GST | rate: `10.00` or `0.00` (GST-free) |
| 10 | Promo | optional, e.g. `$3.300` (discount already applied to the price) |
| 11 | Price ex Levy | per sold-as unit, 3 dp, **ex GST** |
| 12 | Levy | optional container-deposit levy per sold-as unit, 3 dp |
| 13 | Price inc Levy | per sold-as unit, 3 dp, ex GST |
| 14 | Ext Cost inc Levy | line total **ex GST** (qty × price inc levy), 2 dp |
| 15 | GST $ | GST amount for the line, 2 dp |
| 16 | Ext Cost inc GST | line total **inc GST**, 2 dp |

Because Promo and Levy are optional, a line has 5 to 7 numbers after the GST
rate. The **last three numbers are always** ext ex GST, GST $, ext inc GST.
This is the safest way to identify them.

Checked across all samples: `Qty Shipped × Price inc Levy = Ext Cost inc Levy`
for every line.

### Lines inside the table that are not items

- Office-hours / credit-card-fee notice block at the top of page 1. Skip it.
- A customer PO reference in brackets, e.g. `(Inzant PO#nnnnnn)`. Skip it.
- **Note lines** under an item: `PRICE RISE - dd/mm/yy`, or free text such as
  "OUTER SAYS nn INSTEAD OF nn". These are notes, not description text.
  The second kind can change the unit cost, so it is shown to the user as a warning.
- **Wrapped descriptions**: occasionally a second line holds only extra
  description words (no numbers). Join it to the item above.
- **Service Handling Fee**: description plus three numbers (ex GST, GST, inc
  GST). No qty, barcode or item code. It counts towards the invoice total but is
  not a stock item.
- No freight lines appeared in the samples. Freight would be treated the same
  way as the handling fee.

### Short-shipped / not-supplied lines

`Qty Shipped` is `0.000`, `Qty Short` holds the missing quantity, RRP is
replaced by a status word, and the three totals are `0.00`. These are left out
of the Tower CSV (nothing arrived) and listed in the warnings.

## Footer (last page only)

After a `*****` rule and a "Current Zone Summary" (cartons per zone; ignore):

| Label (letter-spaced) | Meaning |
|---|---|
| `Net Amount Before Levy` | ex GST, ex levy |
| `Levy Amount` | total levy |
| `Non Taxable Amount` | GST-free part (ex GST) |
| `Taxable Amount` | taxable part (ex GST) |
| `GST` | total GST |
| `Total Inc GST` | **invoice total inc GST** |
| `Account Balance` | running balance, **not** the invoice total |

Invoice total ex GST = `Non Taxable Amount + Taxable Amount`
(= `Net Amount Before Levy + Levy Amount`). The profile asks the model to copy
both parts, and Python adds them.

### Totals reconciliation (verified on all 21 samples)

- Σ line `Ext Cost inc Levy` + fee ex GST vs. footer ex-GST total: max diff $0.03
- Σ line `Ext Cost inc GST` + fee inc GST vs. `Total Inc GST`: max diff $0.04

Line GST is rounded per line while the footer GST is rounded once, so cent-level
drift is normal. The $0.05 tolerance holds for every sample, though not by much.

## Mapping to the Tower CSV

| Tower column | From |
|---|---|
| Invoice Date | `Transaction Date` → DD/MM/YYYY |
| Invoice Number | `Document No` |
| Item Code | Item Code (verbatim, leading zeros kept) |
| Description | Item Description (+ wrapped continuation) |
| Quantity | **retail units**: Qty Shipped × Units per Outer when Sold As = `OUTER`; Qty Shipped when `UNIT` |
| Cost Inc GST | Price inc Levy × (1 + GST rate) ÷ retail units per Sold As unit, 4 dp. Falls back to Ext Cost inc GST ÷ Quantity if no unit price was copied |
| RRP | RRP (blank when `0.00`, so Tower keeps its existing RRP) |
| Barcode | Barcode (verbatim text; blank when missing) |

Why the unit price rather than the line total: the line total is already rounded to cents,
so dividing it by 12 or 24 drifts in the 4th decimal. A CSV that Tower imported successfully
uses Price inc Levy × 1.1 ÷ units, and the profile reproduces it byte-for-byte. A separate
check (`Qty Shipped × Price inc Levy = Ext Cost inc Levy`, within 1 cent) catches a misread
unit price, because the invoice-total check only covers the line totals.

Why retail units: the RRP column is per single retail item (e.g. a bar of
chocolate, not the box of 24), and the barcode is the retail barcode the shop
scans. Converting outers to units makes cost, RRP and barcode describe the same
thing.

## Credits

No credit notes or returns were in the sample set. The profile treats a line as
a credit when the document title contains "credit" or "adjustment", or when its
quantity or line total is printed negative. Credit rows get a **negative
quantity** with a positive unit cost. Check this against the first real credit
note received.
