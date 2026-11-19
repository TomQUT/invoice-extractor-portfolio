"""Flask app: dropdown, upload -> preview -> download, non-PDF rejection."""

from __future__ import annotations

import io
from typing import Any

import pytest

from tests.conftest import GOLDEN_CSV, FakeReader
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


def test_dropdown_lists_registered_profiles(client) -> None:
    page = client.get("/").get_data(as_text=True)
    assert '<option value="distributors">The Distributors Brisbane</option>' in page


def test_upload_preview_and_download(client, fake_pdf_bytes: bytes) -> None:
    response = upload(client, [(fake_pdf_bytes, "invoice.pdf")])
    assert response.status_code == 200
    card = response.get_json()["invoices"][0]

    assert card["ok"] is True
    assert card["invoice_number"] == "9900123"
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
