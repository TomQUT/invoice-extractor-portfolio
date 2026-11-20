# Barcode lookups

Some suppliers print only their own product code on invoices (Coca-Cola: "Material No.",
Campbells: "ITM NO."), but Tower arrives those suppliers by **barcode**. A lookup file maps the
supplier's code to the barcode the shop scans, and the app fills the Barcode column from it.

File name: `lookups/<invoice type>_barcodes.csv`, e.g. `lookups/coke_barcodes.csv`.

```
Supplier Code,Barcode,Description,Note
953346,9300675079655,375 CAN IB24 COCA-COLA ZERO SUGAR,
951614,,375 CAN 2X10 KIRKS LEMON SQUASH ZERO SUG,scan the single can
```

- `Supplier Code` and `Barcode` are required; any other columns are just notes for you.
- A blank barcode means "not known yet". Converting an invoice with that item FAILs and lists
  it, so you can add it before Tower rejects the import.
- Use the barcode of the **single** can/bottle, not the carton.
- Edit with Notepad or VS Code, not Excel: Excel turns barcodes into `9.30068E+12`.
- These files are store-specific and git-ignored, so copy them to each computer you use, or set
  `INVOICE_LOOKUP_DIR` to a shared folder.
