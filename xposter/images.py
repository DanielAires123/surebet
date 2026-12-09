"""Card image step: render the PNG, upload it to Buffer, return the asset id (or None).

Never raises and never blocks a post: any problem means the post goes out text-only.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from xposter.buffer_client import BufferClient
from xposter.config import XConfig
from xposter.store import XStore

log = logging.getLogger(__name__)


def render_png(html: str) -> bytes:  # indirection so tests can stub the browser
    from xposter.cards import render_png as _render

    return _render(html)


def upload_card(
    client: BufferClient, cfg: XConfig, store: XStore, html: str, name: str, now: datetime
) -> Optional[str]:
    """Asset id of the uploaded card, or None (images off / paused / any failure)."""
    if not cfg.images or store.images_suspended(now):
        return None
    try:
        org = cfg.organization_id or store.data.get("buffer_org_id")
        if not org:
            org, made = client.get_organization_id()
            store.add_requests(made, now)
            if not org:
                log.warning("X card skipped — could not read the Buffer organization id (set BUFFER_ORGANIZATION_ID)")
                store.suspend_images(now + timedelta(hours=1))
                return None
            store.data["buffer_org_id"] = org
        png = render_png(html)
        res = client.upload_image(png, f"{name}.png", org)
        if res.ok:
            return res.asset_id
        log.warning("X card upload failed (%s) — posting text only", res.message)
        if res.status in (401, 403):
            store.suspend_images(now + timedelta(hours=24))  # scope problem: do not retry every post
        elif res.status == 429:
            store.suspend_images(now + timedelta(seconds=min(res.retry_after or 3600, 86400)))
        return None
    except Exception:  # noqa: BLE001 — a broken card must never stop the text post
        log.exception("X card rendering/upload failed — posting text only")
        return None
