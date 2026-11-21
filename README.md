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
Invoice Date,Invoice Number,Item Code,Description,Quantity,Cost Inc GST,RRP,Barcode
05/03/2026,9900123,01234,FAKE CHOC BAR 50G (24),24,1.6500,3.00,2000000000015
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
- One file per invoice, named `<invoice_number>.csv`.

This format is enforced by `invoice_extractor/tower_csv.py` (the only module that writes CSV),
a golden-file test (`tests/golden/tower_expected.csv`, byte-for-byte), a test that fails if
`TOWER_COLUMNS` or `TowerRow` change, and a contract test that runs every registered profile
through the same format checks. **Do not change it.**

## Installing it in the shop

**Follow the deployment guide (kept out of this copy).** It is a step-by-step guide for
someone who has never programmed: install Python, download this project with GitHub Desktop,
add the DeepSeek key, and double-click one file. Afterwards staff just open
`http://<shop PC address>:5000` in a web browser on any computer in the store.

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
| Barcodes for Tower: every row has a barcode, for suppliers Tower arrives by barcode | FAIL | yes |
| Barcode check digits (EAN-8, UPC-A, EAN-13, GTIN-14) | WARN | no |
| Duplicate lines (same code + qty + cost on adjacent rows) | WARN | no |
| Invoice type: the PDF looks like the selected supplier | WARN | no |
| Supplier notes (e.g. a remark that the outer size differs) | WARN | no |
| Lines not supplied (zero quantity, left out of the CSV) | WARN | no |

## Barcode lookups (suppliers that print no barcodes)

Coca-Cola and Campbells invoices print only the supplier's own code (Coke's **Material No.**,
Campbells' **ITM NO.**), but Tower arrives them by **barcode**. The app fills the Barcode column
from `lookups/coke_barcodes.csv` and `lookups/campbells_barcodes.csv`. The optional
`Split Into` column turns a carton or cube into the single packs or cans Tower stocks:

```
Supplier Code,Barcode,Description,Tower Item,Note
953320,9300675079464,600 PET X24 COCA-COLA ZERO SUGAR,COKE NO SUGAR (THE NEW ZERO) 600ML,
```

If an invoice contains a product that isn't in the lookup yet, the **Barcodes for Tower** check
FAILs and lists it, so the CSV is never sent to Tower with blank barcodes. Add the product's
single-can/bottle barcode (from Tower's Supplier Stock Listing or by scanning it) and convert
again. The lookup files are committed (the repo is private), so `git pull` keeps every computer
up to date. See [lookups/README.md](lookups/README.md).

## Web app

In the shop it is started automatically by the install in
the deployment guide (kept out of this copy). For development:

```bash
python -m web.app                       # development server, http://127.0.0.1:5000
python -m web.serve                     # production server (Waitress), same address
python -m web.serve --host 0.0.0.0      # reachable from other PCs on the store network
```

Pick the invoice type, drop one or more PDFs on the page, review each invoice card (header,
checks, line table) and click **Download Tower CSV**. The button is disabled when a check FAILs.
Uploaded PDFs are processed in memory and never saved to disk.

Converted CSVs are saved in a SQLite file, `data/invoices.db`, and listed under **Recent
invoices** on the page, so they can be downloaded again after a restart. CSVs older than
`KEEP_DAYS` (default 365) are deleted when the app starts. Set `DATABASE_PATH` in `.env` to move
the file. Back it up by copying `data/` while the app is stopped.

> **Warning:** the web app has **no login**. Anyone who can reach the port can use it (and
> your DeepSeek credit). Only run it on a trusted network, such as the shop LAN, and never
> expose it to the internet.

### What the Windows install does

`deploy\Install.bat` (run as administrator) calls `deploy\install-windows.ps1 -MakeNetworkPrivate`,
which:

- creates `.venv` and installs `requirements.txt` on the first run, and `.env` from
  `.env.example` if it is missing;
- registers a scheduled task, **Invoice Extractor**, that runs
  `python -m web.serve --host 0.0.0.0` as SYSTEM when Windows boots (before anyone logs in) and
  restarts it if it crashes;
- adds a firewall rule allowing TCP 5000 **only from the local subnet**, on Private/Domain
  networks, and switches a Public network to Private so the rule applies.

`deploy\Restart.bat` installs any new packages and restarts the task (use it after an update or
a `.env` change). `deploy\Uninstall.bat` removes the task and the firewall rule; it leaves
`data/`, `logs/` and the network setting alone. Logs go to `logs/server.log`.

## Importing into Tower

1. In Tower Retailer go to **Stock → Invoice Arrivals → Open Invoice**.
2. Choose the CSV you downloaded from the web app (usually in your **Downloads** folder).
3. **First time for each supplier only**, set up the import template:
   - Date format **DD/MM/YYYY**
   - **1** header line
   - **Comma**-delimited
   - Map the columns in order: Invoice Date, Invoice Number, Item Code, Description, Quantity,
     Cost Inc GST, RRP, Barcode
4. Save the template. Every later invoice from every supplier uses the same layout, so the
   template never needs changing.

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
pytest                 # offline; DeepSeek is mocked
ruff check .
black --check .
python tests/make_fixture.py   # regenerate the fake fixture PDF
```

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
web/                  Flask app + single HTML page, SQLite CSV store, Waitress server
deploy/               Windows Install/Restart/Uninstall .bat files and the scripts they run
lookups/              supplier code -> barcode files (store data; repo is private)
tests/                pytest suite, fake fixture generator, golden CSV
docs/                 supplier layout notes
```

## Privacy

- The Distributors Brisbane profile sends invoice text to DeepSeek for extraction. That includes
  supplier and customer names, addresses and prices. Coca-Cola and Campbell's invoices are
  processed locally.
- Real invoices, CSVs, spreadsheets and `.env` are git-ignored (`*.pdf`, `*.csv`, `*.xlsx`,
  `.env`). The only PDF and CSV in the repo are the **fake** test
  fixture and the golden file, both made of invented data.
- The web app keeps uploads in memory only; PDFs are never saved. Converted CSVs (item codes,
  descriptions, quantities and costs) and each invoice's number, date, total and file name are
  saved in `data/invoices.db` on the PC running the app, for `KEEP_DAYS` days. `data/` and
  `logs/` are git-ignored.
