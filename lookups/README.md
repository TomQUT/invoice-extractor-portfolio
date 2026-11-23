# Starting barcode lists

Some suppliers print only their own product code on invoices (Coca-Cola: "Material No.",
Campbells: "ITM NO."), but Tower arrives those suppliers by **barcode**. The app keeps a barcode
list per supplier in its database and edits it on the **Barcodes page**.

The CSV files here are the **starting lists**. The first time the app runs on a new database,
`lookups/<invoice type>_barcodes.csv` is copied into the database for that supplier. After that
the database is the list that counts: change barcodes on the Barcodes page (or in the
"missing barcodes" boxes on a blocked invoice), not in these files. Editing a CSV here later has
no effect on a running shop.

```
Supplier Code,Barcode,Split Into,Description,Tower Item,Note
953346,9300675079655,,375 CAN IB24 COCA-COLA ZERO SUGAR,,
168117,9327329016620,10,PARK&SIMPS CLS ORIGINAL 200X20,,
308953,,,ARN CHOC TIM TAM 200GM,,scan the single packet
```

- `Supplier Code` and `Barcode` are required; Description, Tower Item and Note are notes for
  people.
- `Split Into` (optional) is for lines invoiced as one unit that Tower stocks as several: a
  cigarette carton (`200X20`) is 10 packs, a Pepsi Max cube is 30 cans.
- A blank barcode means "not known yet"; the product shows on the Barcodes page as needing one.
- If a file has a barcode Excel has mangled (`9.30068E+12`), it is not copied in and the app logs
  why; fix the file and restart.
- These files are your store's product range. They are committed **only because the repo is
  private**. If the repo is ever made public, take them out of git first.
