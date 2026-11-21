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


FAKE_COKE_LOOKUP = (
    "Supplier Code,Barcode,Description\r\n"
    "001201,2000000000015,600 PET X24 FAKE COLA\r\n"
    "001202,2000000000022,375 CAN IB24 FAKE WATER\r\n"
    "001203,2000000000039,375 CAN 2X10 FAKE GINGER ZERO SUGAR\r\n"
)


def test_coke_upload_without_barcodes_is_blocked() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    response = upload(client, [(pdf_from_layout_fixture("coke"), "coke.pdf")], invoice_type="coke")
    card = response.get_json()["invoices"][0]
    statuses = {check["name"]: check for check in card["checks"]}

    assert card["blocked"] is True
    assert statuses["Barcodes for Tower"]["status"] == "FAIL"
    assert "lookups/coke_barcodes.csv" in statuses["Barcodes for Tower"]["message"]
    assert len(statuses["Barcodes for Tower"]["details"]) == 3


def test_coke_web_upload_uses_local_reader(isolated_lookup_dir) -> None:
    (isolated_lookup_dir / "coke_barcodes.csv").write_text(FAKE_COKE_LOOKUP, encoding="utf-8")
    client = create_app(reader_factory=unexpected_api_call).test_client()

    response = upload(client, [(pdf_from_layout_fixture("coke"), "coke.pdf")], invoice_type="coke")
    assert response.status_code == 200
    card = response.get_json()["invoices"][0]
    assert card["ok"], card["error"]
    assert not card["blocked"], card["checks"]
    assert card["totals"] == {"ex_gst": "$136.79", "gst": "$11.28", "inc_gst": "$148.07"}
    assert card["charges"] == []
    assert [row[2:] for row in card["rows"]] == [
        ["001201", "600 PET X24 FAKE COLA", "48", "1.6693", "", "2000000000015"],
        ["001202", "375 CAN IB24 FAKE WATER", "24", "1.0000", "", "2000000000022"],
        ["001203", "375 CAN 2X10 FAKE GINGER ZERO SUGAR", "20", "2.1973", "", "2000000000039"],
    ]
    download = client.get(card["download_url"])
    assert download.status_code == 200
    assert 'filename="9900000400.csv"' in download.headers["Content-Disposition"]
    expected_line = (
        b"08/04/2026,9900000400,001203,375 CAN 2X10 FAKE GINGER ZERO SUGAR,20,2.1973,,"
        b"2000000000039\r\n"
    )
    assert expected_line in download.data


FAKE_CAMPBELLS_LOOKUP = (
    "Supplier Code,Barcode,Split Into,Description\r\n"
    "009001,2000000000015,,FAKE CHIPS 50GM\r\n"
    "009002,2000000000022,,FAKE SPRAY 250ML\r\n"
)


def test_campbells_upload_without_barcodes_is_blocked() -> None:
    client = create_app(reader_factory=unexpected_api_call).test_client()
    response = upload(
        client, [(pdf_from_layout_fixture("campbells"), "campbells.pdf")], invoice_type="campbells"
    )
    card = response.get_json()["invoices"][0]
    assert card["blocked"] is True


def test_campbells_split_into_turns_a_case_into_units(isolated_lookup_dir) -> None:
    lookup = FAKE_CAMPBELLS_LOOKUP.replace(",,FAKE SPRAY", ",3,FAKE SPRAY")
    (isolated_lookup_dir / "campbells_barcodes.csv").write_text(lookup, encoding="utf-8")
    client = create_app(reader_factory=unexpected_api_call).test_client()
    response = upload(
        client, [(pdf_from_layout_fixture("campbells"), "campbells.pdf")], invoice_type="campbells"
    )
    card = response.get_json()["invoices"][0]
    # FAKE SPRAY: 2 each at $5.50 -> 6 units at $1.8333; RRP stays blank for Campbells
    assert card["rows"][1][3:] == ["FAKE SPRAY 250ML", "6", "1.8333", "", "2000000000022"]


def test_campbells_web_upload_uses_supplied_stock_and_validates_fees(isolated_lookup_dir) -> None:
    (isolated_lookup_dir / "campbells_barcodes.csv").write_text(
        FAKE_CAMPBELLS_LOOKUP, encoding="utf-8"
    )
    client = create_app(reader_factory=unexpected_api_call).test_client()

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
        ],
    ]
    download = client.get(card["download_url"])
    assert download.status_code == 200
    assert 'filename="90001.csv"' in download.headers["Content-Disposition"]
    assert b",009002,FAKE SPRAY 250ML,2,5.5000,,2000000000022\r\n" in download.data
