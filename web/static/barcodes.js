const form = document.getElementById("barcode-form");
const formTitle = document.getElementById("form-title");
const formStatus = document.getElementById("form-status");
const fields = {
  supplier_code: document.getElementById("field-code"),
  barcode: document.getElementById("field-barcode"),
  description: document.getElementById("field-description"),
  split_into: document.getElementById("field-split"),
  tower_item: document.getElementById("field-tower"),
  note: document.getElementById("field-note"),
};
const search = document.getElementById("search");
const list = document.getElementById("list");
const listTitle = document.getElementById("list-title");
const listSummary = document.getElementById("list-summary");
const exportLink = document.getElementById("export-link");
const LIST_COLUMNS = ["Item number", "Description", "Barcode", "Split into", "Name in Tower", "Note", ""];
let entries = [];

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) { node.className = className; }
  if (text != null) { node.textContent = text; }
  return node;
}

function supplier() {
  return document.querySelector('input[name="supplier"]:checked').value;
}

function supplierName() {
  const checked = document.querySelector('input[name="supplier"]:checked');
  return document.querySelector(`label[for="${checked.id}"] span`).textContent;
}

function setStatus(kind, text) {
  formStatus.className = `form-status ${kind}`;
  formStatus.textContent = text;
}

function clearForm() {
  for (const input of Object.values(fields)) { input.value = ""; }
  formTitle.textContent = "Add a product";
  setStatus("", "");
  fields.supplier_code.focus();
}

function editEntry(entry) {
  fields.supplier_code.value = entry.supplier_code;
  fields.barcode.value = entry.barcode;
  fields.description.value = entry.description;
  fields.split_into.value = entry.split_into ?? "";
  fields.tower_item.value = entry.tower_item;
  fields.note.value = entry.note;
  formTitle.textContent = `Change ${entry.description || entry.supplier_code}`;
  setStatus("", "");
  form.scrollIntoView({ block: "nearest", behavior: "smooth" });
  fields.barcode.focus();
  fields.barcode.select();
}

function matches(entry, query) {
  if (!query) { return true; }
  const haystack = [entry.supplier_code, entry.barcode, entry.description, entry.tower_item, entry.note]
    .join(" ").toLowerCase();
  return query.toLowerCase().split(/\s+/).every(word => haystack.includes(word));
}

function renderList() {
  const shown = entries.filter(entry => matches(entry, search.value.trim()));
  // Products still waiting for a barcode go first.
  shown.sort((a, b) => Number(Boolean(a.barcode)) - Number(Boolean(b.barcode)));
  const waiting = entries.filter(entry => !entry.barcode).length;
  listTitle.textContent = `${supplierName()} products`;
  listSummary.textContent = `${entries.length} products` +
    (waiting ? `, ${waiting} still without a barcode` : ", all with a barcode") +
    (shown.length !== entries.length ? `. Showing ${shown.length}.` : ".");

  if (!shown.length) {
    list.replaceChildren(element("p", "charge-empty", entries.length ? "No products match that search." : "No products yet. Add the first one above."));
    return;
  }
  const wrap = element("div", "table-wrap");
  const table = element("table");
  table.setAttribute("aria-label", listTitle.textContent);
  const head = table.createTHead().insertRow();
  for (const column of LIST_COLUMNS) {
    const cell = element("th", null, column);
    cell.scope = "col";
    head.appendChild(cell);
  }
  const body = table.createTBody();
  for (const entry of shown) {
    const row = body.insertRow();
    if (!entry.barcode) { row.className = "needs-barcode"; }
    row.append(
      element("td", "mono", entry.supplier_code),
      element("td", "wrap", entry.description || "—"),
      element("td", "mono", entry.barcode || "No barcode yet"),
      element("td", "num", entry.split_into ?? ""),
      element("td", "wrap", entry.tower_item),
      element("td", "wrap", entry.note)
    );
    const actions = element("td", "row-actions");
    const edit = element("button", "link-button", "Change");
    edit.type = "button";
    edit.addEventListener("click", () => editEntry(entry));
    const remove = element("button", "link-button danger", "Delete");
    remove.type = "button";
    remove.addEventListener("click", () => deleteEntry(entry));
    actions.append(edit, remove);
    row.appendChild(actions);
  }
  wrap.appendChild(table);
  list.replaceChildren(wrap);
}

async function loadList() {
  exportLink.href = `/barcodes/${supplier()}.csv`;
  try {
    const response = await fetch(`/api/barcodes/${supplier()}`);
    const data = await response.json();
    entries = data.barcodes;
  } catch (error) {
    entries = [];
    listSummary.textContent = "Could not load the list. Refresh the page to try again.";
    return;
  }
  renderList();
}

async function deleteEntry(entry) {
  const name = entry.description || entry.supplier_code;
  if (!window.confirm(`Delete ${name} (${entry.supplier_code}) from the ${supplierName()} list?`)) { return; }
  const response = await fetch(`/api/barcodes/${supplier()}/${encodeURIComponent(entry.supplier_code)}`, { method: "DELETE" });
  if (response.ok) {
    setStatus("ok", `Deleted ${name}.`);
    loadList();
  } else {
    setStatus("bad", "Could not delete it. Refresh the page and try again.");
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  const payload = {};
  for (const [name, input] of Object.entries(fields)) { payload[name] = input.value.trim(); }
  if (!payload.supplier_code) {
    setStatus("bad", "Enter the item number from the invoice.");
    fields.supplier_code.focus();
    return;
  }
  try {
    const response = await fetch(`/api/barcodes/${supplier()}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      setStatus("bad", data.error);
      fields.barcode.select();
      return;
    }
    const saved = data.barcode;
    await loadList();
    clearForm();
    setStatus("ok", `Saved ${saved.description || saved.supplier_code}${saved.barcode ? ": " + saved.barcode : ""}.`);
  } catch (error) {
    setStatus("bad", "Could not save. Check the app is running and try again.");
  }
});

// A scanner types the barcode and presses Enter: save straight away.
fields.barcode.addEventListener("keydown", event => {
  if (event.key === "Enter") {
    event.preventDefault();
    form.requestSubmit();
  }
});
document.getElementById("clear-button").addEventListener("click", clearForm);
search.addEventListener("input", renderList);
for (const radio of document.querySelectorAll('input[name="supplier"]')) {
  radio.addEventListener("change", () => { clearForm(); loadList(); });
}
loadList();
