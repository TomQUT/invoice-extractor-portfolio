"""Flask app: supplier selector, upload, preview, download and file validation."""

from __future__ import annotations

import io
from typing import Any

import pytest
from reportlab.pdfgen import canvas

from tests.conftest import FIXTURES_DIR, GOLDEN_CSV, FakeReader
from web.app import create_app


@pytest.fixture
def client(distributors_answer: dict[str, Any]):
    app = create_app(reader_factory=lambda: FakeReader(distributors_answer))
    app.config["TESTING"] = True
    return app.test_client()


def upload(client, files: list[tuple[bytes, str]], invoice_type: str = "distributors"):
    data: dict[str, Any] = {"invoice_type": invoice_type}
    data["files"] = [(io.BytesIO(content), name) for content, name in files]
    return client.post("/convert", data=data, content_type="multipart/form-data")


def test_supplier_selector_loads_each_logo(client) -> None:
    page = client.get("/").get_data(as_text=True)
    for profile_id, extension in [("distributors", "jpg"), ("coke", "png"), ("campbells", "png")]:
        assert f'id="supplier-{profile_id}" name="invoice_type"' in page
        path = f"/static/suppliers/{profile_id}.{extension}"
        assert f'src="{path}"' in page
        response = client.get(path)
        assert response.status_code == 200
        assert response.mimetype.startswith("image/")


def test_upload_preview_and_download(client, fake_pdf_bytes: bytes) -> None:
    response = upload(client, [(fake_pdf_bytes, "invoice.pdf")])
    assert response.status_code == 200
    card = response.get_json()["invoices"][0]

    assert card["ok"] is True
    assert card["invoice_number"] == "9900123"
    assert card["totals"] == {"ex_gst": "$228.21", "gst": "$21.38", "inc_gst": "$249.59"}
    assert card["charges"] == [
        {"description": "Service Handling Fee", "ex_gst": "$9.00", "inc_gst": "$9.90"}
    ]
    assert card["blocked"] is False
    assert len(card["rows"]) == 8
    assert card["rows"][0][:2] == ["05/03/2026", "9900123"]
    statuses = {check["name"]: check["status"] for check in card["checks"]}
    assert statuses["Totals match invoice"] == "PASS"

    download = client.get(card["download_url"])
    assert download.status_code == 200
    assert download.mimetype == "text/csv"
    assert 'filename="9900123.csv"' in download.headers["Content-Disposition"]
    assert download.data == GOLDEN_CSV.read_bytes()


def test_totals_fail_disables_download(distributors_answer: dict[str, Any], fake_pdf_bytes) -> None:
    distributors_answer["total_inc_gst"] = "999.99"
    distributors_answer["non_taxable_amount"] = ""
    app = create_app(reader_factory=lambda: FakeReader(distributors_answer))
    card = upload(app.test_client(), [(fake_pdf_bytes, "invoice.pdf")]).get_json()["invoices"][0]
    assert card["blocked"] is True
    assert card["download_url"] is None
    assert card["totals"]["inc_gst"] == "$999.99"
    assert any(check["status"] == "FAIL" for check in card["checks"])


def test_non_pdf_is_rejected(client, fake_pdf_bytes: bytes) -> None:
    files = [(b"Invoice Date,Invoice Number\n", "sneaky.pdf"), (b"hello", "notes.txt")]
    cards = upload(client, files).get_json()["invoices"]
    assert [card["ok"] for card in cards] == [False, False]
    assert "Not a PDF" in cards[0]["error"]


def test_mixed_batch_converts_the_pdf(client, fake_pdf_bytes: bytes) -> None:
    cards = upload(client, [(b"hello", "notes.txt"), (fake_pdf_bytes, "a.pdf")]).get_json()[
        "invoices"
    ]
    assert [card["ok"] for card in cards] == [False, True]


def test_unknown_invoice_type_is_rejected(client, fake_pdf_bytes: bytes) -> None:
    response = upload(client, [(fake_pdf_bytes, "a.pdf")], invoice_type="mystery")
    assert response.status_code == 400
    assert "Unknown invoice type" in response.get_json()["error"]


def test_no_files_is_rejected(client) -> None:
    response = client.post("/convert", data={"invoice_type": "distributors"})
    assert response.status_code == 400


def test_unknown_download_token_is_404(client) -> None:
    assert client.get("/download/does-not-exist").status_code == 404


def test_download_and_history_survive_restart(
    distributors_answer: dict[str, Any], fake_pdf_bytes: bytes
) -> None:
    first = create_app(reader_factory=lambda: FakeReader(distributors_answer)).test_client()
    card = upload(first, [(fake_pdf_bytes, "invoice.pdf")]).get_json()["invoices"][0]

    restarted = create_app(reader_factory=lambda: FakeReader(distributors_answer)).test_client()
    download = restarted.get(card["download_url"])
    assert download.status_code == 200
    assert download.data == GOLDEN_CSV.read_bytes()

    history = restarted.get("/history").get_json()["history"]
    assert len(history) == 1
    assert history[0]["invoice_number"] == "9900123"
    assert history[0]["supplier"] == card["supplier"]
    assert history[0]["total_inc_gst"] == "$249.59"
    assert history[0]["source_name"] == "invoice.pdf"
    assert history[0]["download_url"] == card["download_url"]


def test_blocked_invoice_is_not_saved(distributors_answer: dict[str, Any], fake_pdf_bytes) -> None:
    distributors_answer["total_inc_gst"] = "999.99"
    distributors_answer["non_taxable_amount"] = ""
    client = create_app(reader_factory=lambda: FakeReader(distributors_answer)).test_client()
    upload(client, [(fake_pdf_bytes, "invoice.pdf")])
    assert client.get("/history").get_json()["history"] == []


def test_page_has_history_section(client) -> None:
    page = client.get("/").get_data(as_text=True)
    assert 'id="history"' in page


def pdf_from_layout_fixture(profile_id: str) -> bytes:
    invoice = (FIXTURES_DIR / f"fake_{profile_id}_text.txt").read_text(encoding="utf-8")
    pdf = io.BytesIO()
    document = canvas.Canvas(pdf, pagesize=(1000, 500))
    for page in invoice.split("===== PAGE ")[1:]:
        text = document.beginText(36, 460)
        text.setFont("Courier", 10, leading=16)
        for line in page.splitlines()[1:]:
            text.textLine(line)
        document.drawText(text)
        document.showPage()
    document.save()
    return pdf.getvalue()


def unexpected_api_call() -> None:
    raise AssertionError("Local invoice readers do not use DeepSeek")


FAKE_COKE_BARCODES = [
    {"supplier_code": "001201", "barcode": "2000000000015"},
    {"supplier_code": "001202", "barcode": "2000000000022"},
    {"supplier_code": "001203", "barcode": "2000000000039"},
]


def save_barcode(client, supplier: str, **payload: Any):
    return client.post(f"/api/barcodes/{supplier}", json=payload)


def app_with_barcodes(supplier: str, entries: list[dict[str, Any]]):
    """A test client whose database already holds these barcodes."""
    client = create_app(reader_factory=unexpected_api_call).test_client()
    for entry in entries:
        response = save_barcode(client, supplier, **entry)
        assert response.status_code == 200, response.get_json()
    return client


def test_coke_upload_without_barcodes_is_blocked() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    response = upload(client, [(pdf_from_layout_fixture("coke"), "coke.pdf")], invoice_type="coke")
    card = response.get_json()["invoices"][0]
    statuses = {check["name"]: check for check in card["checks"]}

    assert card["blocked"] is True
    assert statuses["Barcodes for Tower"]["status"] == "FAIL"
    assert "Barcodes page" in statuses["Barcodes for Tower"]["message"]
    assert len(statuses["Barcodes for Tower"]["details"]) == 3
    assert card["supplier_id"] == "coke"
    assert [item["supplier_code"] for item in card["missing_barcodes"]] == [
        "001201",
        "001202",
        "001203",
    ]
    assert card["missing_barcodes"][0]["description"] == "600 PET X24 FAKE COLA"


def test_coke_web_upload_uses_local_reader() -> None:
    client = app_with_barcodes("coke", FAKE_COKE_BARCODES)

    response = upload(client, [(pdf_from_layout_fixture("coke"), "coke.pdf")], invoice_type="coke")
    assert response.status_code == 200
    card = response.get_json()["invoices"][0]
    assert card["ok"], card["error"]
    assert not card["blocked"], card["checks"]
    assert card["totals"] == {"ex_gst": "$136.79", "gst": "$11.28", "inc_gst": "$148.07"}
    assert card["charges"] == []
    assert [row[2:] for row in card["rows"]] == [
        ["001201", "600 PET X24 FAKE COLA", "48", "1.6693", "", "2000000000015", "1.5175"],
        ["001202", "375 CAN IB24 FAKE WATER", "24", "1.0000", "", "2000000000022", "1.0000"],
        [
            "001203",
            "375 CAN 2X10 FAKE GINGER ZERO SUGAR",
            "20",
            "2.1973",
            "",
            "2000000000039",
            "1.9975",
        ],
    ]
    download = client.get(card["download_url"])
    assert download.status_code == 200
    assert 'filename="9900000400.csv"' in download.headers["Content-Disposition"]
    expected_line = (
        b"08/04/2026,9900000400,001203,375 CAN 2X10 FAKE GINGER ZERO SUGAR,20,2.1973,,"
        b"2000000000039,1.9975,0.00,11.28,148.07\r\n"
    )
    assert expected_line in download.data


FAKE_CAMPBELLS_BARCODES = [
    {"supplier_code": "009001", "barcode": "2000000000015"},
    {"supplier_code": "009002", "barcode": "2000000000022"},
]


def test_campbells_upload_without_barcodes_is_blocked() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    response = upload(
        client, [(pdf_from_layout_fixture("campbells"), "campbells.pdf")], invoice_type="campbells"
    )
    card = response.get_json()["invoices"][0]
    assert card["blocked"] is True


def test_campbells_split_into_turns_a_case_into_units() -> None:
    entries = [dict(FAKE_CAMPBELLS_BARCODES[0]), dict(FAKE_CAMPBELLS_BARCODES[1], split_into="3")]
    client = app_with_barcodes("campbells", entries)
    response = upload(
        client, [(pdf_from_layout_fixture("campbells"), "campbells.pdf")], invoice_type="campbells"
    )
    card = response.get_json()["invoices"][0]
    # FAKE SPRAY: 2 each at $5.50 -> 6 units at $1.8333; RRP stays blank for Campbells
    assert card["rows"][1][3:] == [
        "FAKE SPRAY 250ML",
        "6",
        "1.8333",
        "",
        "2000000000022",
        "1.6667",
    ]


def test_campbells_web_upload_uses_supplied_stock_and_validates_fees() -> None:
    client = app_with_barcodes("campbells", FAKE_CAMPBELLS_BARCODES)

    pdf = pdf_from_layout_fixture("campbells")
    response = upload(client, [(pdf, "campbells.pdf")], invoice_type="campbells")
    assert response.status_code == 200
    card = response.get_json()["invoices"][0]
    assert card["ok"], card["error"]
    assert not card["blocked"], card["checks"]
    assert card["totals"] == {"ex_gst": "$33.64", "gst": "$3.36", "inc_gst": "$37.00"}
    assert card["charges"] == [{"description": "FUEL LEVY", "ex_gst": "$1.00", "inc_gst": "$1.10"}]
    assert card["rows"] == [
        [
            "08/04/2026",
            "90001",
            "009001",
            "FAKE CHIPS 50GM",
            "12",
            "2.0750",
            "",
            "2000000000015",
            "1.8867",
        ],
        [
            "08/04/2026",
            "90001",
            "009002",
            "FAKE SPRAY 250ML",
            "2",
            "5.5000",
            "",
            "2000000000022",
            "5.0000",
        ],
    ]
    download = client.get(card["download_url"])
    assert download.status_code == 200
    assert 'filename="90001.csv"' in download.headers["Content-Disposition"]
    assert b",009002,FAKE SPRAY 250ML,2,5.5000,,2000000000022,5.0000,1.10,3.36,37.00\r\n" in (
        download.data
    )


def test_adding_barcodes_unblocks_the_invoice_without_a_restart() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    pdf = pdf_from_layout_fixture("coke")
    assert upload(client, [(pdf, "coke.pdf")], invoice_type="coke").get_json()["invoices"][0][
        "blocked"
    ]

    for code, barcode in [
        ("001201", "2000000000015"),
        ("1202", "2000000000022"),  # leading zeros dropped, as Excel would
        ("001203", "2000000000039"),
    ]:
        response = save_barcode(client, "coke", supplier_code=code, barcode=barcode)
        assert response.status_code == 200, response.get_json()

    card = upload(client, [(pdf, "coke.pdf")], invoice_type="coke").get_json()["invoices"][0]
    assert not card["blocked"], card["checks"]
    assert card["missing_barcodes"] == []
    assert [row[7] for row in card["rows"]] == ["2000000000015", "2000000000022", "2000000000039"]


def test_barcodes_survive_a_restart() -> None:
    first = create_app(reader_factory=unexpected_api_call).test_client()
    save_barcode(first, "campbells", supplier_code="009001", barcode="2000000000015")
    restarted = create_app(reader_factory=unexpected_api_call).test_client()
    barcodes = restarted.get("/api/barcodes/campbells").get_json()["barcodes"]
    assert [(entry["supplier_code"], entry["barcode"]) for entry in barcodes] == [
        ("009001", "2000000000015")
    ]


SEED_LINE = (
    "INSERT INTO barcodes (supplier, code_key, supplier_code, barcode, split_into, description,"
    " tower_item, note, updated_at) VALUES ('coke', '1201', '001201', '2000000000015', NULL,"
    " 'FAKE COLA 100% NATURAL: 600ML', 'O''NEILL COLA', '', '2026-01-01T00:00:00+00:00')"
    " ON CONFLICT (supplier, code_key) DO NOTHING;\n"
)


def test_starting_barcodes_load_once_and_edits_survive_restarts(tmp_path, monkeypatch) -> None:
    seed = tmp_path / "seed.sql"
    seed.write_text("-- starting barcodes\n" + SEED_LINE, encoding="utf-8")
    monkeypatch.setenv("BARCODE_SEED_FILE", str(seed))
    client = create_app(reader_factory=unexpected_api_call).test_client()
    (entry,) = client.get("/api/barcodes/coke").get_json()["barcodes"]
    assert entry["description"] == "FAKE COLA 100% NATURAL: 600ML"  # % and : kept as text
    assert entry["tower_item"] == "O'NEILL COLA"

    save_barcode(client, "coke", supplier_code="001201", barcode="2000000000022")
    restarted = create_app(reader_factory=unexpected_api_call).test_client()
    (entry,) = restarted.get("/api/barcodes/coke").get_json()["barcodes"]
    assert entry["barcode"] == "2000000000022"  # the seed never overwrites an edit


def test_the_real_starting_barcodes_load(monkeypatch) -> None:
    """db/seed_barcodes.sql loads cleanly (on PostgreSQL too, in CI)."""
    monkeypatch.delenv("BARCODE_SEED_FILE")
    client = create_app(reader_factory=unexpected_api_call).test_client()
    for supplier in ("coke", "campbells"):
        entries = client.get(f"/api/barcodes/{supplier}").get_json()["barcodes"]
        assert entries, f"no starting barcodes for {supplier}"
        assert all(entry["barcode"] for entry in entries)


def test_health_check_reports_the_database(client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_bad_barcode_is_refused_with_a_reason() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    response = save_barcode(client, "coke", supplier_code="001201", barcode="2000000000016")
    assert response.status_code == 400
    assert "check digit" in response.get_json()["error"]
    assert client.get("/api/barcodes/coke").get_json()["barcodes"] == []


def test_quick_add_from_an_invoice_keeps_the_split() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    save_barcode(client, "campbells", supplier_code="009002", barcode="", split_into="3")
    response = save_barcode(
        client,
        "campbells",
        supplier_code="009002",
        barcode="2000000000022",
        description="FAKE SPRAY 250ML",
        keep_existing_details=True,
    )
    saved = response.get_json()["barcode"]
    assert saved["split_into"] == 3
    assert saved["description"] == "FAKE SPRAY 250ML"


def test_delete_unknown_product_is_404() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    assert client.delete("/api/barcodes/coke/999999").status_code == 404


def test_suppliers_without_a_lookup_have_no_barcode_list() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    assert client.get("/api/barcodes/distributors").status_code == 404
    assert client.get("/api/barcodes/mystery").status_code == 404


def test_barcode_list_downloads_as_csv() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    save_barcode(
        client,
        "campbells",
        supplier_code="009100",
        barcode="2000000000015",
        split_into="10",
        description="FAKE SMOKES, 200X20",
    )
    response = client.get("/barcodes/campbells.csv")
    assert response.status_code == 200
    assert 'filename="campbells_barcodes.csv"' in response.headers["Content-Disposition"]
    assert response.data == (
        b"Supplier Code,Barcode,Split Into,Description,Tower Item,Note\r\n"
        b'009100,2000000000015,10,"FAKE SMOKES, 200X20",,\r\n'
    )


def test_barcodes_page_lists_only_suppliers_that_need_barcodes(client) -> None:
    page = client.get("/barcodes").get_data(as_text=True)
    assert 'id="supplier-coke"' in page
    assert 'id="supplier-campbells"' in page
    assert 'id="supplier-distributors"' not in page
    assert 'href="/barcodes"' in client.get("/").get_data(as_text=True)
