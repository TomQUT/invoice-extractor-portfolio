"""Click through the real pages in a browser, as was done by hand while building them.

Runs the app on a free port with an empty test database and drives it with Playwright
(Chromium). Skipped when Playwright or its browser isn't installed; GitHub Actions installs both.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest

from tests.test_web import pdf_from_layout_fixture, unexpected_api_call
from web.app import create_app

playwright_api = pytest.importorskip("playwright.sync_api")

FAKE_CHIPS = "2000000000015"
FAKE_SPRAY = "2000000000022"


@pytest.fixture
def live_url() -> Iterator[str]:
    """The app served on a free local port (the autouse fixture gives it an empty database)."""
    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, create_app(reader_factory=unexpected_api_call))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def page(live_url: str) -> Iterator[Any]:
    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except playwright_api.Error as error:
            pytest.skip(f"Chromium isn't installed for Playwright: {error}")
        page = browser.new_page(base_url=live_url)
        page.set_default_timeout(10_000)
        yield page
        browser.close()


def test_pages_link_to_each_other(page) -> None:
    page.goto("/")
    page.get_by_role("link", name="Barcodes").click()
    playwright_api.expect(page.get_by_role("heading", name="Barcodes", exact=True)).to_be_visible()
    page.get_by_role("link", name="Invoices").click()
    playwright_api.expect(page.get_by_role("heading", name="Invoice to Tower CSV")).to_be_visible()


def test_barcodes_page_refuses_mistakes_and_saves_a_product(page) -> None:
    expect = playwright_api.expect
    page.goto("/barcodes")
    page.locator('label[for="supplier-campbells"]').click()
    expect(page.locator("#list-summary")).to_contain_text("0 products")

    page.fill("#field-code", "009001")
    page.fill("#field-description", "FAKE CHIPS 50GM")
    page.fill("#field-barcode", "2000000000016")  # wrong check digit
    page.press("#field-barcode", "Enter")  # a scanner presses Enter
    expect(page.locator("#form-status")).to_contain_text("check digit")

    page.fill("#field-barcode", "12345678901234")  # carton code
    page.press("#field-barcode", "Enter")
    expect(page.locator("#form-status")).to_contain_text("carton")

    page.fill("#field-barcode", FAKE_CHIPS)
    page.press("#field-barcode", "Enter")
    expect(page.locator("#form-status")).to_contain_text("Saved FAKE CHIPS 50GM")
    expect(page.locator("#list tbody tr")).to_have_count(1)
    expect(page.locator("#list tbody tr").first).to_contain_text(FAKE_CHIPS)

    # The same barcode can't go on a second product.
    page.fill("#field-code", "009002")
    page.fill("#field-barcode", FAKE_CHIPS)
    page.press("#field-barcode", "Enter")
    expect(page.locator("#form-status")).to_contain_text("already saved for 009001")

    page.fill("#search", "nothing like this")
    expect(page.locator("#list")).to_contain_text("No products match")
    page.fill("#search", "chips")
    expect(page.locator("#list tbody tr")).to_have_count(1)

    page.on("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Delete").click()
    expect(page.locator("#form-status")).to_contain_text("Deleted")
    expect(page.locator("#list-summary")).to_contain_text("0 products")


def test_missing_barcodes_can_be_scanned_on_the_invoice_card(page, tmp_path) -> None:
    expect = playwright_api.expect
    pdf = tmp_path / "campbells.pdf"
    pdf.write_bytes(pdf_from_layout_fixture("campbells"))

    page.goto("/")
    page.locator('label[for="supplier-campbells"]').click()
    page.set_input_files("#file-input", str(pdf))
    card = page.locator("article.card").first
    expect(card.get_by_role("button", name="Download Tower CSV")).to_be_disabled()
    rows = card.locator(".fix-row")
    expect(rows).to_have_count(2)

    rows.nth(0).locator("input").fill("123")  # too short: refused with a reason
    rows.nth(0).locator("input").press("Enter")
    expect(rows.nth(0).locator(".fix-status")).to_contain_text("digits")

    for index, barcode in enumerate((FAKE_CHIPS, FAKE_SPRAY)):
        rows.nth(index).locator("input").fill(barcode)
        rows.nth(index).locator("input").press("Enter")
        expect(rows.nth(index).locator(".fix-status")).to_contain_text(f"Saved {barcode}")

    card.get_by_role("button", name="Convert again").click()
    fixed = page.locator("article.card").first
    expect(fixed.get_by_role("link", name="Download Tower CSV")).to_be_visible()
    expect(fixed.locator(".fix-box")).to_have_count(0)

    page.goto("/barcodes")
    page.locator('label[for="supplier-campbells"]').click()
    expect(page.locator("#list tbody tr")).to_have_count(2)  # kept for next time
