const NUMERIC_COLUMNS = new Set(["Quantity", "Cost Inc GST", "RRP", "Excl. GST", "Incl. GST"]);
const drop = document.getElementById("drop");
const fileInput = document.getElementById("file-input");
const statusLine = document.getElementById("status");
const results = document.getElementById("results");
const historySection = document.getElementById("history");
const historyList = document.getElementById("history-list");
const HISTORY_COLUMNS = ["Converted", "Supplier", "Invoice number", "Invoice date", "Total incl. GST", "File", "CSV"];

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) { node.className = className; }
  if (text != null) { node.textContent = text; }
  return node;
}

function renderHeader(invoice) {
  const header = element("header");
  const heading = element("div", "invoice-heading");
  const identity = element("div");
  identity.append(
    element("span", "invoice-label", "Invoice number"),
    element("h2", "invoice-number", invoice.invoice_number || "Unavailable")
  );
  const total = element("div", "total-block");
  total.append(
    element("span", "invoice-label", "Total incl. GST"),
    element("strong", "invoice-total", invoice.totals.inc_gst || "Unavailable")
  );
  heading.append(identity, total);
  const meta = [invoice.supplier, invoice.invoice_date, invoice.document_type].filter(Boolean);
  header.append(
    heading,
    element("p", "invoice-meta", meta.join(" · ")),
    element("p", "source-file", invoice.source_name)
  );
  return header;
}

function renderTotals(totals) {
  const list = element("dl", "totals");
  for (const [label, value] of [["Total excl. GST", totals.ex_gst], ["GST", totals.gst]]) {
    if (value == null) { continue; }
    const item = element("div");
    item.append(element("dt", null, label), element("dd", null, value));
    list.appendChild(item);
  }
  return list;
}

function renderChecks(checks) {
  const list = element("ul", "checks");
  for (const check of checks) {
    const item = element("li", check.status === "FAIL" ? "check failure" : "check");
    item.append(element("strong", null, check.name + " · "), document.createTextNode(check.message));
    if (check.details.length) {
      const details = element("ul");
      for (const detail of check.details) { details.appendChild(element("li", null, detail)); }
      item.appendChild(details);
    }
    list.appendChild(item);
  }
  return list;
}

function renderTable(columns, rows, label) {
  const wrap = element("div", "table-wrap");
  const table = element("table");
  table.setAttribute("aria-label", label);
  const head = table.createTHead().insertRow();
  for (const column of columns) {
    const cell = element("th", NUMERIC_COLUMNS.has(column) ? "num" : null, column);
    cell.scope = "col";
    head.appendChild(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const tableRow = body.insertRow();
    row.forEach((value, index) => {
      tableRow.appendChild(element("td", NUMERIC_COLUMNS.has(columns[index]) ? "num" : null, value));
    });
  }
  wrap.appendChild(table);
  return wrap;
}

function renderCharges(charges) {
  const section = element("section");
  const title = "Freight and other charges";
  section.appendChild(element("h3", null, title));
  if (charges.length) {
    const rows = charges.map(charge => [charge.description, charge.ex_gst ?? "—", charge.inc_gst ?? "—"]);
    section.appendChild(renderTable(["Charge", "Excl. GST", "Incl. GST"], rows, title));
  } else {
    section.appendChild(element("p", "charge-empty", "None listed on this invoice."));
  }
  return section;
}

function renderDownload(invoice) {
  const holder = element("div", "actions");
  if (invoice.blocked) {
    const button = element("button", "primary", "Download Tower CSV");
    button.type = "button";
    button.disabled = true;
    holder.append(button, element("span", "blocked-note", "Resolve the failed checks to download."));
  } else {
    const link = element("a", "primary", "Download Tower CSV");
    link.href = invoice.download_url;
    holder.appendChild(link);
  }
  return holder;
}

async function postConversion(supplierId, files) {
  const form = new FormData();
  form.append("invoice_type", supplierId);
  for (const file of files) { form.append("files", file); }
  return fetch("/convert", { method: "POST", body: form });
}

function renderFixRow(invoice, item, onSaved) {
  const row = element("div", "fix-row");
  const inputId = `fix-${invoice.supplier_id}-${item.supplier_code}-${Math.random().toString(36).slice(2, 8)}`;
  const label = element("label", "fix-name", item.description);
  label.htmlFor = inputId;
  const input = element("input");
  input.id = inputId;
  input.inputMode = "numeric";
  input.autocomplete = "off";
  input.placeholder = "Scan barcode";
  const save = element("button", "secondary", "Save");
  save.type = "button";
  const status = element("span", "fix-status");
  status.setAttribute("role", "status");

  async function saveBarcode() {
    const barcode = input.value.trim();
    if (!barcode) { input.focus(); return; }
    save.disabled = true;
    try {
      const response = await fetch(`/api/barcodes/${invoice.supplier_id}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          supplier_code: item.supplier_code,
          barcode,
          description: item.description,
          keep_existing_details: true,
        }),
      });
      const data = await response.json();
      if (!response.ok) {
        status.className = "fix-status bad";
        status.textContent = data.error;
        input.select();
        return;
      }
      status.className = "fix-status ok";
      status.textContent = `Saved ${data.barcode.barcode}.`;
      row.classList.add("saved");
      onSaved(row);
    } catch (error) {
      status.className = "fix-status bad";
      status.textContent = "Could not save. Try again.";
    } finally {
      save.disabled = false;
    }
  }

  save.addEventListener("click", saveBarcode);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); saveBarcode(); }
  });
  row.append(element("span", "mono", item.supplier_code), label, input, save, status);
  return row;
}

function renderFixBox(invoice, file, card) {
  const box = element("section", "fix-box");
  const count = invoice.missing_barcodes.length;
  box.append(
    element("h3", null, `Add ${count === 1 ? "the missing barcode" : `the ${count} missing barcodes`}`),
    element("p", null, "Scan the single item (not the box or carton). Barcodes are saved for next time, and you can change them on the Barcodes page.")
  );
  const rows = [];
  const again = element("button", "primary", "Convert again");
  again.type = "button";
  again.disabled = true;
  const note = element("span", "blocked-note", file ? "" : "Upload the PDF again to convert it.");

  function onSaved(savedRow) {
    again.disabled = !file;
    const next = rows.find(row => !row.classList.contains("saved"));
    if (next) { next.querySelector("input").focus(); } else if (file) { again.focus(); }
    const left = rows.filter(row => !row.classList.contains("saved")).length;
    note.textContent = left ? `${left} still to add.` : "All added. Convert again to finish.";
    note.className = left ? "blocked-note" : "form-status ok";
  }

  for (const item of invoice.missing_barcodes) {
    const row = renderFixRow(invoice, item, onSaved);
    rows.push(row);
    box.appendChild(row);
  }

  again.addEventListener("click", async () => {
    again.disabled = true;
    note.className = "blocked-note";
    note.textContent = "Converting…";
    try {
      const response = await postConversion(invoice.supplier_id, [file]);
      const data = await response.json();
      if (!response.ok) { note.textContent = data.error; again.disabled = false; return; }
      card.replaceWith(renderCard(data.invoices[0], file));
      loadHistory();
    } catch (error) {
      note.textContent = "Could not convert. Try again.";
      again.disabled = false;
    }
  });
  const actions = element("div", "fix-actions");
  actions.append(again, note);
  box.appendChild(actions);
  return box;
}

function renderCard(invoice, file) {
  const card = element("article", "card");
  if (!invoice.ok) {
    card.append(element("h2", "invoice-number", invoice.source_name), element("div", "error", invoice.error));
    return card;
  }

  card.appendChild(renderHeader(invoice));
  const totals = renderTotals(invoice.totals);
  if (totals.childElementCount) { card.appendChild(totals); }
  card.appendChild(renderCharges(invoice.charges));
  const issues = invoice.checks.filter(check => check.status === "WARN" || check.status === "FAIL");
  if (issues.length) { card.appendChild(renderChecks(issues)); }
  if (invoice.missing_barcodes && invoice.missing_barcodes.length) {
    card.appendChild(renderFixBox(invoice, file, card));
  }
  if (invoice.rows.length) {
    const items = element("section");
    items.append(element("h3", null, "Line items"), renderTable(invoice.columns, invoice.rows, "Line items"));
    card.appendChild(items);
  }
  card.appendChild(renderDownload(invoice));
  return card;
}

function formatConvertedAt(isoText) {
  const date = new Date(isoText);
  return Number.isNaN(date.getTime()) ? isoText : date.toLocaleString();
}

function renderHistory(entries) {
  const wrap = element("div", "table-wrap");
  const table = element("table");
  table.setAttribute("aria-label", "Recent invoices");
  const head = table.createTHead().insertRow();
  for (const column of HISTORY_COLUMNS) {
    const cell = element("th", column === "Total incl. GST" ? "num" : null, column);
    cell.scope = "col";
    head.appendChild(cell);
  }
  const body = table.createTBody();
  for (const entry of entries) {
    const row = body.insertRow();
    row.append(
      element("td", null, formatConvertedAt(entry.created_at)),
      element("td", null, entry.supplier),
      element("td", null, entry.invoice_number || "—"),
      element("td", null, entry.invoice_date || "—"),
      element("td", "num", entry.total_inc_gst || "—"),
      element("td", null, entry.source_name)
    );
    const linkCell = element("td");
    const link = element("a", null, "Download");
    link.href = entry.download_url;
    link.setAttribute("aria-label", `Download ${entry.csv_filename}`);
    linkCell.appendChild(link);
    row.appendChild(linkCell);
  }
  wrap.appendChild(table);
  return wrap;
}

async function loadHistory() {
  try {
    const response = await fetch("/history");
    if (!response.ok) { return; }
    const data = await response.json();
    historySection.hidden = data.history.length === 0;
    historyList.replaceChildren(renderHistory(data.history));
  } catch (error) {
    // History is a convenience; the upload flow works without it.
  }
}

async function upload(files) {
  if (drop.disabled || !files.length) { return; }
  const supplier = document.querySelector('input[name="invoice_type"]:checked');
  // Keep the File objects so a blocked invoice can be converted again after adding barcodes.
  const chosen = Array.from(files);

  drop.disabled = true;
  statusLine.textContent = `Reading ${chosen.length} invoice${chosen.length === 1 ? "" : "s"}…`;
  try {
    const response = await postConversion(supplier.value, chosen);
    if (response.status === 413) {
      statusLine.textContent = "This batch is too large. Upload fewer PDFs at a time.";
      return;
    }
    const data = await response.json();
    if (!response.ok) {
      statusLine.textContent = data.error;
      return;
    }
    const cards = document.createDocumentFragment();
    data.invoices.forEach((invoice, index) => cards.appendChild(renderCard(invoice, chosen[index])));
    results.prepend(cards);
    statusLine.textContent = "Upload complete.";
    loadHistory();
  } catch (error) {
    statusLine.textContent = "Could not process the upload. Try again.";
  } finally {
    drop.disabled = false;
    fileInput.value = "";
  }
}

drop.addEventListener("click", () => fileInput.click());
drop.addEventListener("dragover", event => {
  event.preventDefault();
  if (!drop.disabled) { drop.classList.add("over"); }
});
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", event => {
  event.preventDefault();
  drop.classList.remove("over");
  upload(event.dataTransfer.files);
});
fileInput.addEventListener("change", () => upload(fileInput.files));
loadHistory();
