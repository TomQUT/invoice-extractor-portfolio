# invoice-extractor

Turns supplier PDF invoices (exported text PDFs, not scans) into **one fixed Tower Systems
CSV format**, so each supplier's Tower import template only has to be set up once.

```
  Distributors PDF ─► DistributorsProfile ─┐
  Coca-Cola PDF    ─► CokeProfile         ─┼─► list[TowerRow] ─► tower_csv.py ─► ONE fixed Tower CSV
  Campbell's PDF   ─► CampbellsProfile    ─┘
```

How one invoice is processed:

```
PDF ─► pdfplumber layout text ─► the supplier's reader extracts invoice data
    ─► the selected profile maps them to TowerRow objects (Python does all arithmetic, Decimal)
    ─► validation (totals, anti-hallucination, barcodes, ...) ─► tower_csv.py writes the CSV
```

- `distributors` reads The Distributors Brisbane tax invoices using DeepSeek.
- `coke` reads Coca-Cola Europacific Partners Australia tax invoices locally, without an API key.
  It converts cases to retail units, uses Material No. as Item Code, and leaves RRP and Barcode
  blank because the invoices omit them.
- `campbells` reads Campbell's tax invoices locally, without an API key. It uses the supplied
  quantity and the printed case pack size, keeps the recommended retail price when printed,
  and includes payment fees and fuel levies in the totals check.

## The output format (frozen)

```
Invoice Date,Invoice Number,Item Code,Description,Quantity,Cost Inc GST,RRP,Barcode,Cost Ex GST,Freight Inc GST,Total GST,Total Inc GST
05/03/2026,9900123,01234,FAKE CHOC BAR 50G (24),24,1.6500,3.00,2000000000015,1.5000,9.90,21.38,249.59
```

- One header line, comma-delimited, UTF-8 without BOM, CRLF line endings, quotes only when needed.
- `Invoice Date` is DD/MM/YYYY. `Item Code` is the supplier's stock code (leading zeros kept).
- `Quantity` is in **retail units** (an outer of 24 = 24). Credits/returns are negative.
- `Cost Inc GST` is the cost of **one retail unit** including GST, **4 dp** (rounded half-up),
  worked out from the invoice's unit price: e.g. 37.420 ex GST per outer of 12 →
  37.420 × 1.10 ÷ 12 = `3.4302`. This was checked byte-for-byte against a CSV that Tower
  imported successfully.
- `RRP` is 2 dp.
- `RRP` is blank when the supplier prints none (Coca-Cola), and always blank for Campbells, so
  Tower keeps your own sell price. Distributors invoices fill it from the invoice.
- `Barcode` is text, never reformatted.
- `Cost Ex GST` is the same unit cost **excluding** GST, 4 dp. It is for reference and for the
  app's own checks. **Don't map it in Tower:** given an ex-GST cost ("Cost Ex-Tax Price"), Tower
  adds 10% to every line, GST-free ones included. Tower's "Cost Price" box takes `Cost Inc GST`
  (column 6) as invoiced, which is what the template uses.
- `Freight Inc GST` (fees, levies and card surcharges **including GST**, `0.00` when none),
  `Total GST` and `Total Inc GST` are the invoice's printed figures, repeated on every line.
  Tower's "Freight" box adds the amount as given to the invoice total and takes 1/11 of it as
  GST, so it must include GST (a Campbells surcharge given as $3.29 ex GST left Tower 33c short).
  Quantity × Cost Inc GST + freight adds up to the printed total.
- **Rounding adjustment:** 4 dp unit costs can leave Tower's total a cent off the printed one
  (60.82 × 1.1 ÷ 24 = 2.787583… is written as 2.7876). The app then nudges the unit cost of the
  line with the largest quantity by 0.0001 at a time until Tower's total (quantity × Cost Price,
  unrounded, plus Freight) lands exactly on the printed total. Only gaps under 5 cents are
  adjusted; anything bigger is a real mistake and blocks the CSV.
- One file per invoice, named `<invoice_number>.csv`.

This format is enforced by `invoice_extractor/tower_csv.py` (the only module that writes CSV),
a golden-file test (`tests/golden/tower_expected.csv`, byte-for-byte), a test that fails if
`TOWER_COLUMNS` or `TowerRow` change, and a contract test that runs every registered profile
through the same format checks. Do not change columns 1-12 or their order: Tower templates depend
on them. New columns may only be added at the end.

## Installing it in the shop

Every push to `main` or `test` runs the tests on GitHub Actions; when they pass, GitHub builds
a Docker image and publishes it to `ghcr.io/<owner>/invoice-extractor` (`:latest` from `main`,
`:test` from `test`). The shop computer runs that image with Portainer or Docker Compose, using
[`docker-compose.yml`](docker-compose.yml). Follow the deployment guide (kept out of this copy).
Staff then open `http://<shop PC address>:5000` in a web browser on any computer in the store.

## Developer setup

Python 3.10+ (tested on 3.12, Windows and WSL Ubuntu).

```bash
python -m venv .venv
.venv\Scripts\activate                  # Windows; on Linux/WSL: source .venv/bin/activate
pip install -r requirements-dev.txt     # or requirements.txt if you don't need the tests
copy .env.example .env                  # Linux/WSL: cp .env.example .env; then add your key
```

`.env`:

```
DEEPSEEK_API_KEY=sk-...
# optional:
# DEEPSEEK_MODEL=deepseek-flash      (default)  or deepseek-v4-pro for hard layouts
# DEEPSEEK_MAX_TOKENS=16384          raise if you get a "cut off" error on very long invoices
```

## Checks

Every invoice is checked before its CSV can be downloaded. Problems are shown on the invoice
card; a FAIL disables the **Download Tower CSV** button.

| Check | Result when it fails | Blocks CSV? |
|---|---|---|
| Totals: Σ line totals (+ fees) = printed invoice total, ex and inc GST, within $0.05 | FAIL | yes |
| Unit prices: quantity × unit price = printed line total, within 1 cent | FAIL | yes |
| Values found in PDF: every item code, barcode and quantity is on its line in the PDF text | FAIL | yes |
| Required fields: invoice number, date, and description/qty/cost on every row | FAIL | yes |
| CSV adds up for Tower: quantity × unit cost in the CSV (+ fees) = printed total to the cent (inc GST), and within $0.05 ex GST | FAIL | yes |
| Barcodes for Tower: every row has a barcode, for suppliers Tower arrives by barcode | FAIL | yes |
| Barcode check digits (EAN-8, UPC-A, EAN-13, GTIN-14) | WARN | no |
| Duplicate lines (same code + qty + cost on adjacent rows) | WARN | no |
| Invoice type: the PDF looks like the selected supplier | WARN | no |
| Supplier notes (e.g. a remark that the outer size differs) | WARN | no |
| Lines not supplied (zero quantity, left out of the CSV) | WARN | no |

## Barcode lookups (suppliers that print no barcodes)

Coca-Cola and Campbells invoices print only the supplier's own code (Coke's **Material No.**,
Campbells' **ITM NO.**), but Tower arrives them by **barcode**. The app keeps a barcode list per
supplier in its database and fills the Barcode column from it. An optional **Split into**
turns a carton or cube into the single packs or cans Tower stocks (a 200X20 carton = 10 packs).

Edit the list in the app, never in a file:

- **Barcodes page** (`/barcodes`, linked at the top of the app): search, add, change or delete
  products. Scan the single item into the Barcode box; a scanner's Enter saves it. Mis-scans
  (wrong check digit), carton codes (14 digits) and a barcode already used by another product
  are refused with a reason. **Download as CSV** gives a copy for backups or for looking at in
  Excel.
- **On a blocked invoice:** if the **Barcodes for Tower** check FAILs, the card lists each product
  without a barcode with a box to scan it into. Save them, click **Convert again**, and the CSV
  is ready. The barcodes are kept for every later invoice.

Item numbers are matched ignoring leading zeros (`1331` = `001331`), because Excel drops them.

A new database starts with the lists in **`db/seed_barcodes.sql`** (one `INSERT` per product,
loaded once before the app serves; it never overwrites a product edited on the Barcodes page).
To make a fresh install start with everything scanned so far, regenerate it from a running
database with `python -m web.seed > db/seed_barcodes.sql` and commit it.

## Web app

Run it from the project folder:

```bash
python -m web.app                       # development server, http://127.0.0.1:5000
python -m web.serve                     # production server (Waitress), same address
python -m web.serve --host 0.0.0.0      # reachable from other PCs on the store network
```

Pick the invoice type, drop one or more PDFs on the page, review each invoice card (header,
checks, line table) and click **Download Tower CSV**. The button is disabled when a check FAILs.
Uploaded PDFs are processed in memory and never saved to disk.

Converted CSVs and the barcode lists are kept in the **database**. In the shop that is a
PostgreSQL container running alongside the app (see [docker-compose.yml](docker-compose.yml)),
given to the app as `DATABASE_URL`. Without `DATABASE_URL`, for development, the app uses a
SQLite file (`DATABASE_PATH`, default `data/invoices.db`) with the same tables.

Before the app serves its first request it **prepares the database**: it waits for it to accept
connections, creates any missing tables and, on a new database, loads `db/seed_barcodes.sql`.
`/healthz` reports whether the database answers (Docker's health check uses it). CSVs are listed
under **Recent invoices** and deleted after `KEEP_DAYS` (default 365); barcodes are kept until
someone deletes them. **Back up the database** (see the deployment guide (kept out of this copy)).

> **Warning:** the web app has **no login**. Anyone who can reach the port can use it (and
> your DeepSeek credit). Only run it on a trusted network, such as the shop LAN, and never
> expose it to the internet.

## Importing into Tower

1. In Tower Retailer go to **Stock → Invoice Arrivals → Open Invoice**.
2. Choose the CSV you downloaded from the web app (usually in your **Downloads** folder).
3. **First time for each supplier only**, set up the import template. Fill in the bottom
   settings **first**, because Tower checks each column as soon as it is entered:
   - **Lines In File Header: 1**, **Date Format: DD/MM/YYYY**, comma delimited ticked,
     "Field Enclosed With Quote" unticked.
   - Then the columns:

     | Tower box | Column | Row/Value |
     |---|---|---|
     | Invoice Number | 2 | blank |
     | Invoice Date | 1 | blank |
     | Freight | 10 | 2 |
     | Total Invoice Amount | 12 | 2 |
     | Total GST Amount | 11 | 2 |
     | Barcode | 8 | |
     | Supplier Stock Code | 3 | |
     | Item Description | 4 | |
     | Quantity | 5 | |
     | Cost Price | **6** | |
     | Cost Ex-Tax Price | **blank** | |
     | Retail Price, PLU, Order Number, Tax Rate | blank | |

     The CSV is the same for every supplier, so every supplier's template uses exactly these
     numbers. Retail Price stays blank so Tower keeps your own sell prices.
4. Save the template. Every later invoice from that supplier uses the same layout.
5. Before saving the arrival, check Tower's **Invoice Total (Inc. GST)** matches the printed
   invoice total. Tower works out **GST Total (calculated)** from each product's own **Tax
   Group**, not from the CSV. If it differs from the invoice's GST, a product's Tax Group doesn't
   match what the supplier charges: change it under **Stock → Stock Screen** (Tax Group → Save),
   then remove and re-add that line on the arrival.

## Adding a new invoice type

1. Collect a few real PDFs from the supplier and print the layout text the readers see:
   `python -c "from invoice_extractor.pdf_text import extract_text; print(extract_text('their.pdf').joined())"`
2. Write your findings in `docs/<supplier>-layout.md` (structure only, no real data).
3. Create `invoice_extractor/profiles/<supplier>.py` with a subclass of `InvoiceProfile`:
   - `id`, `display_name`
   - `local_reader`: supply a reader when the layout can be parsed directly from the PDF text
   - For DeepSeek, use `prompt_instructions` to describe what to copy and include the common keys
     in `json_schema` (`invoice_number`, `invoice_date`,
     `document_type`, `total_ex_gst`, `total_inc_gst`, and per line `description`, `item_code`,
     `barcode`, `quantity`, `unit_price_ex_gst`, `line_total_ex_gst`, `line_total_inc_gst`,
     `note`)
   - `looks_like(text)`: spot this supplier's name/website in the text
   - `to_tower_rows(raw)`: return `list[TowerRow]`, with all arithmetic in `Decimal`
   - override `printed_total_ex_gst` / `printed_total_inc_gst` if the totals are printed oddly
4. Register it: add one line to `PROFILES` in `invoice_extractor/profiles/__init__.py`.
5. Add an invented `tests/fixtures/fake_<id>_llm.json` for DeepSeek or
   `tests/fixtures/fake_<id>_text.txt` for a local reader so the contract test covers it.
6. Run `pytest` and `ruff check .`. The frozen-format tests must still pass unchanged.

No other file needs to change: the web page's supplier choices read the registry. Add a logo
for it to `web/static/suppliers/` and `SUPPLIER_LOGOS` in `web/app.py` if you like.

## Development

```bash
python -m playwright install chromium   # once, for the browser tests
pytest                 # offline; DeepSeek is mocked
ruff check .
black --check .
python tests/make_fixture.py   # regenerate the fake fixture PDF
```

The suite covers, besides unit tests: 19 anonymised real invoices (each must convert with no
blocks or missing barcodes, Tower's total must land exactly on the printed total, and the CSV
must match its golden file; `tests/test_real_invoices.py`). Those invoices carry real supplier
prices, so they are kept out of this public copy and their tests are skipped here. Also: the starting barcode list, the
database setup, and browser tests (Playwright) of the Barcodes page and the invoice cards' scan
boxes. GitHub Actions runs it all twice, on SQLite and on PostgreSQL, before building the image.
After an intentional change to the CSV output, run `python tests/make_real_goldens.py` and
review the diff.

Project layout:

```
invoice_extractor/
  pdf_text.py         PDF -> layout text per page
  llm_client.py       DeepSeek request/response (generic)
  models.py           RawInvoice (LLM JSON), ValidationResult, ConversionResult
  conversions.py      Decimal/date helpers (GST, unit cost, parsing)
  tower_csv.py        FROZEN Tower format: TOWER_COLUMNS, TowerRow, write_tower_csv
  validation.py       one function per check
  pipeline.py         convert(pdf, profile, reader) -> ConversionResult
  errors.py           NoTextError, LLMError, ValidationFailed, ...
  profiles/           supplier profiles and the PROFILES registry
web/                  Flask app (invoice page + Barcodes page), database layer, Waitress server
db/                   seed_barcodes.sql: the starting barcode lists for a new database
tests/                pytest suite, fake fixture generator, golden CSV
docs/                 supplier layout notes, Docker deploy guide
Dockerfile            the app image (Waitress on port 5000, data in /app/data)
docker-compose.yml    runs the published image (Compose or a Portainer stack)
.github/workflows/    CI: tests + lint, then build and push the image to ghcr.io
```

## Privacy

- The Distributors Brisbane profile sends invoice text to DeepSeek for extraction. That includes
  supplier and customer names, addresses and prices. Coca-Cola and Campbell's invoices are
  processed locally.
- Real invoices, CSVs, spreadsheets and `.env` are git-ignored (`*.pdf`, `*.csv`, `*.xlsx`,
  `.env`). The only PDF and CSVs in this copy are the **fake** test
  fixture and its golden file, made of invented data. The real invoices used in testing are not
  included.
- The web app keeps uploads in memory only; PDFs are never saved. Converted CSVs (item codes,
  descriptions, quantities and costs) and each invoice's number, date, total and file name are
  saved in the shop's database, for `KEEP_DAYS` days. The local development database (`data/`) and
  `logs/` are git-ignored.
