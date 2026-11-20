# Barcode lookups

Some suppliers print only their own product code on invoices (Coca-Cola: "Material No.",
Campbells: "ITM NO."), but Tower arrives those suppliers by **barcode**. A lookup file maps the
supplier's code to the barcode the shop scans, and the app fills the Barcode column from it.

File name: `lookups/<invoice type>_barcodes.csv`, e.g. `lookups/coke_barcodes.csv`.

```
Supplier Code,Barcode,Split Into,Description,Note
953346,9300675079655,,375 CAN IB24 COCA-COLA ZERO SUGAR,
168117,9327329016620,10,PARK&SIMPS CLS ORIGINAL 200X20,
308953,,,ARN CHOC TIM TAM 200GM,scan the single packet
```

- `Supplier Code` and `Barcode` are required; any other columns are just notes for you.
- `Split Into` (optional) is for lines invoiced as one unit that Tower stocks as several: a
  cigarette carton (`200X20`) is 10 packs, a Pepsi Max cube is 30 cans. Quantity is multiplied
  by it, and unit cost and RRP divided by it. Leave it blank when the invoice's pack size is
  already right.
- A blank barcode means "not known yet". Converting an invoice with that item FAILs and lists
  it, so you can add it before Tower rejects the import.
- Use the barcode of the **single** can/bottle, not the carton.
- Edit with Notepad or VS Code, not Excel: Excel turns barcodes into `9.30068E+12`.
- These files are your store's product range. They are committed to the repo **only because
  the repo is private**, so `git pull` brings them to every computer. If the repo is ever made
  public, take them out of git first (see `.gitignore`).
