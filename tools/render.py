"""Lädt eine Seite in Chromium und schreibt das HTML nach stdout.

Eigener Prozess, weil ein abgestürzter Browser Playwright endlos blockieren kann;
der Aufrufer (unires.fetch) setzt ein hartes Zeitlimit und startet neu.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unires import config  # noqa: E402  setzt PLAYWRIGHT_BROWSERS_PATH

from playwright.sync_api import TimeoutError, sync_playwright  # noqa: E402

HTTP_ERROR = 3


def main(url: str, variant: str) -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(**({"channel": "chromium"} if variant == "full" else {}))
        page = browser.new_page(user_agent=config.USER_AGENT, locale="de-DE")
        resp = page.goto(url, wait_until="domcontentloaded", timeout=25000)
        if resp and resp.status >= 400:
            print(f"HTTP {resp.status} (Browser)", file=sys.stderr)
            return HTTP_ERROR
        try:
            page.wait_for_load_state("networkidle", timeout=6000)
        except TimeoutError:
            pass  # Seiten mit Dauerverbindungen werden nie "idle"
        sys.stdout.buffer.write(page.content().encode())
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
