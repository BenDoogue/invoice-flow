"""Take README screenshots with Playwright against a running app.

    streamlit run app.py --server.port 8733   # with a fresh INVOICEFLOW_DB
    python scripts/screenshots.py --url http://localhost:8733 --out docs/screenshots
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


def settle(page: Page, extra_ms: int = 900) -> None:
    page.wait_for_selector('[data-testid="stAppViewContainer"]')
    page.wait_for_load_state("networkidle")
    try:
        page.wait_for_function(
            "() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(extra_ms)


def errors(page: Page) -> list[str]:
    return [e.inner_text()[:400] for e in page.query_selector_all('[data-testid="stException"]')]


def shot(page: Page, out: Path, name: str, full: bool = True) -> None:
    page.mouse.move(2, 890)  # park the mouse so no tooltip/hover state leaks into the shot
    errs = errors(page)
    if errs:
        print(f"!! exception on {name}: {errs}", file=sys.stderr)
    if full:  # Streamlit scrolls inside stMain, so grow the viewport to fit the content
        h = page.evaluate("() => { const m = document.querySelector('[data-testid=\"stMain\"]');"
                          " return m ? m.scrollHeight : document.body.scrollHeight; }")
        w = page.viewport_size["width"]
        page.set_viewport_size({"width": w, "height": max(900, min(int(h) + 40, 4000))})
        page.wait_for_timeout(700)
    page.screenshot(path=str(out / f"{name}.png"), full_page=full)
    page.set_viewport_size({"width": page.viewport_size["width"], "height": 900})
    print("saved", out / f"{name}.png")


def goto(page: Page, url: str) -> None:
    page.goto(url)
    settle(page)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8733")
    ap.add_argument("--out", default="docs/screenshots")
    ap.add_argument("--mobile", action="store_true", help="also take a 390px-wide shot")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base = args.url.rstrip("/")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        goto(page, f"{base}/")
        shot(page, out, "00-empty", full=False)

        page.get_by_role("button", name="Process inbox").click()
        page.wait_for_timeout(1500)
        settle(page, 1500)
        shot(page, out, "01-overview")

        goto(page, f"{base}/review")
        page.get_by_text("Canterbury Cups", exact=False).first.click()
        settle(page)
        shot(page, out, "02-review-injection")

        page.get_by_text("Te Aro Tea", exact=False).first.click()
        settle(page)
        shot(page, out, "03-review-fraud")

        page.get_by_text("Southern Alps", exact=False).first.click()
        settle(page)
        # correct the GST like a reviewer would
        gst = page.get_by_label("GST", exact=True)
        gst.fill("74.25")
        gst.press("Tab")
        tot = page.get_by_label("Total (inc GST)", exact=True)
        tot.fill("569.25")
        tot.press("Tab")
        settle(page)
        shot(page, out, "04-review-edit")
        page.get_by_role("button", name="Approve & post").click()
        settle(page, 1500)

        goto(page, f"{base}/inbox")
        page.locator('[data-testid="stDataFrame"]').first.wait_for()
        # select the first row via the row-selection checkbox column
        box = page.locator('[data-testid="stDataFrame"]').first.bounding_box()
        page.mouse.click(box["x"] + 18, box["y"] + 38 + 35 * 5 + 17)
        settle(page)
        shot(page, out, "05-inbox")

        goto(page, f"{base}/ledger")
        shot(page, out, "06-ledger")
        goto(page, f"{base}/audit")
        shot(page, out, "07-audit")
        goto(page, f"{base}/settings")
        shot(page, out, "08-settings")

        if args.mobile:
            m = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            goto(m, f"{base}/")
            shot(m, out, "09-mobile", full=False)
        browser.close()


if __name__ == "__main__":
    main()
