"""HTML -> PNG (Playwright/Chromium, already a project dependency). 2x resolution, auto-fit."""

from __future__ import annotations

import logging
from typing import Mapping

from xposter.cards import tokens as T

log = logging.getLogger(__name__)

_FIT_JS = """() => {
  const f = document.querySelector('.frame'), i = document.querySelector('.inner'); let z = 1;
  const over = () => i.scrollHeight > i.clientHeight + 1 || i.scrollWidth > i.clientWidth + 1;
  i.style.setProperty('--fit', z);
  while (over() && z > 0.6) { z -= 0.02; i.style.setProperty('--fit', z.toFixed(2)); }
  return z;
}"""


def render_many(cards: Mapping[str, str], *, scale: int = T.SCALE) -> dict[str, bytes]:
    """Render several HTML cards with one browser. Long content shrinks (never overflows)."""
    from playwright.sync_api import sync_playwright

    out: dict[str, bytes] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": T.WIDTH, "height": T.HEIGHT}, device_scale_factor=scale)
            for name, html in cards.items():
                page.set_content(html, wait_until="load")
                try:  # web fonts are best-effort; the stack falls back to system fonts offline
                    page.evaluate("document.fonts.ready.then(() => true)")
                except Exception:  # noqa: BLE001
                    log.warning("web fonts not ready for %s — using fallback fonts", name)
                zoom = page.evaluate(_FIT_JS)
                if zoom < 1:
                    log.info("card %s shrunk to %.0f%% to fit", name, zoom * 100)
                out[name] = page.screenshot(type="png")
        finally:
            browser.close()
    return out


def render_png(html: str, *, scale: int = T.SCALE) -> bytes:
    return render_many({"card": html}, scale=scale)["card"]
