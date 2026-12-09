"""Card images on X posts: upload goes straight to Buffer (no hosting); every failure falls back to text."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from decimal import Decimal

import httpx

from surebet.models import ArbOutcome, Arbitrage
from xposter import images as images_mod
from xposter.buffer_client import BufferClient
from xposter.config import XConfig
from xposter.formatting import caption_surebet, caption_valuebet, format_surebet, X_POST_MAX, x_weighted_length
from xposter.publisher import XPublisher
from xposter.recap import publish_recaps
from tests.test_xposter import NOW, arb, vb, with_stakes

PNG = b"\x89PNG\r\n\x1a\nfake"


def cfg(**kw) -> XConfig:
    base = dict(enabled=True, dry_run=False, api_key="secret-key", channel_id="chan1", pacing=False, recaps=False,
                images=True, organization_id="org1")
    base.update(kw)
    return XConfig(**base)


class Server:
    """Mock of api.buffer.com + uploads.buffer.com."""

    def __init__(self, upload_status=201, post_handler=None):
        self.uploads, self.posts, self.upload_status, self.post_handler = [], [], upload_status, post_handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "uploads.buffer.com":
            self.uploads.append(request)
            if self.upload_status in (200, 201):
                return httpx.Response(self.upload_status, json={"id": "asset1", "status": "ready", "type": "image"})
            return httpx.Response(self.upload_status, headers={"retry-after": "120"}, json={"error": "x"})
        body = json.loads(request.content)
        self.posts.append(body)
        if self.post_handler:
            return self.post_handler(body)
        return httpx.Response(200, json={"data": {"createPost": {"post": {"id": f"p{len(self.posts)}"}}}})

    def client(self) -> BufferClient:
        return BufferClient("secret-key", "chan1", transport=httpx.MockTransport(self), sleep=lambda s: None)


def make(server, **kw):
    state: dict = {}
    return XPublisher(cfg(**kw), state, client=server.client(), now=lambda: NOW), state


def stub_render(monkeypatch, fail=False):
    def fake(html):
        if fail:
            raise RuntimeError("no chromium")
        return PNG
    monkeypatch.setattr(images_mod, "render_png", fake)


def test_upload_sends_tus_headers_and_bytes_and_returns_asset_id():
    s = Server()
    res = s.client().upload_image(PNG, "card.png", "org1")
    assert res.ok and res.asset_id == "asset1"
    req = s.uploads[0]
    assert req.headers["tus-resumable"] == "1.0.0" and req.headers["upload-length"] == str(len(PNG))
    meta = dict(kv.split(" ") for kv in req.headers["upload-metadata"].split(","))
    assert base64.b64decode(meta["filename"]) == b"card.png" and base64.b64decode(meta["organizationId"]) == b"org1"
    assert req.content == PNG and req.headers["authorization"] == "Bearer secret-key"


def test_post_with_card_uses_caption_asset_and_full_text_as_alt(monkeypatch):
    stub_render(monkeypatch)
    s = Server()
    a = with_stakes(arb())
    pub, state = make(s)
    pub.publish([a])
    assert len(s.uploads) == 1 and len(s.posts) == 1
    inp = s.posts[0]["variables"]["input"]
    assert inp["assets"] == [{"image": {"id": "asset1", "metadata": {"altText": format_surebet(a)}}}]
    assert inp["text"] == caption_surebet(a) and "Bet7 @" not in inp["text"]
    assert state["requests"]["2026-10-01"] == 1  # uploads are not API requests


def test_organization_id_is_looked_up_once_and_cached(monkeypatch):
    stub_render(monkeypatch)

    def posts(body):
        if "organizations" in body["query"]:
            return httpx.Response(200, json={"data": {"account": {"organizations": [{"id": "orgX"}]}}})
        return httpx.Response(200, json={"data": {"createPost": {"post": {"id": "p"}}}})

    s = Server(post_handler=posts)
    pub, state = make(s, organization_id="")
    pub.publish([with_stakes(arb()), with_stakes(arb(event="A – B", content_hash="h2"))])
    assert state["buffer_org_id"] == "orgX"
    assert sum("organizations" in p["query"] for p in s.posts) == 1


def test_missing_scope_falls_back_to_text_and_pauses_images(monkeypatch):
    stub_render(monkeypatch)
    s = Server(upload_status=403)
    a1, a2 = with_stakes(arb()), with_stakes(arb(event="X – Y", content_hash="h2"))
    pub, state = make(s)
    pub.publish([a1, a2])
    assert len(s.uploads) == 1  # second post does not retry the upload
    assert all("assets" not in p["variables"]["input"] for p in s.posts)
    assert s.posts[0]["variables"]["input"]["text"] == format_surebet(a1) or s.posts[1]["variables"]["input"]["text"] == format_surebet(a1)
    assert state["images_suspended_until"]


def test_render_failure_still_posts_text(monkeypatch):
    stub_render(monkeypatch, fail=True)
    s = Server()
    pub, _ = make(s)
    pub.publish([with_stakes(arb())])
    assert s.uploads == [] and len(s.posts) == 1 and "assets" not in s.posts[0]["variables"]["input"]


def test_buffer_rejecting_the_card_post_retries_text_only(monkeypatch):
    stub_render(monkeypatch)
    calls = []

    def posts(body):
        calls.append(body)
        if "assets" in body["variables"]["input"]:
            return httpx.Response(200, json={"data": {"createPost": {"message": "Asset asset1 failed."}}})
        return httpx.Response(200, json={"data": {"createPost": {"post": {"id": "ok"}}}})

    s = Server(post_handler=posts)
    pub, state = make(s)
    pub.publish([with_stakes(arb())])
    assert len(calls) == 2 and "assets" not in calls[1]["variables"]["input"]
    assert pub.counts["posted"] == 1 and state["requests"]["2026-10-01"] == 2


def test_images_off_means_plain_text_post(monkeypatch):
    stub_render(monkeypatch)
    s = Server()
    pub, _ = make(s, images=False)
    pub.publish([with_stakes(arb())])
    assert s.uploads == [] and "assets" not in s.posts[0]["variables"]["input"]


def test_dry_run_neither_renders_nor_uploads(monkeypatch):
    stub_render(monkeypatch, fail=True)
    s = Server()
    pub, _ = make(s, dry_run=True)
    pub.publish([with_stakes(arb())])
    assert s.uploads == [] and s.posts == []


def test_captions_fit_and_name_the_player():
    a = with_stakes(arb(event="Zalgiris Kaunas – Baskonia"))
    a.raw = {"player": "DJ Stewart Jr"}
    a.event_datetime = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
    cap = caption_surebet(a)
    assert "👤 DJ Stewart Jr" in cap and "@" not in cap and x_weighted_length(cap) <= X_POST_MAX
    v = vb()
    v.raw = {"matchup": "Hapoel – Cedevita"}
    v.event = "Urban Krofliĉ"
    cv = caption_valuebet(v)
    assert "Hapoel vs Cedevita" in cv and "👤 Urban Krofliĉ" in cv and "Not risk-free" in cv


def test_recap_posts_card_with_short_caption(monkeypatch):
    stub_render(monkeypatch)
    s = Server()
    now = datetime(2026, 10, 1, 22, 8, tzinfo=timezone.utc)
    state = {"history": [{"at": "2026-10-01T10:00:00+00:00", "kind": "surebet", "pct": "5.00", "eur": "5.00", "books": ["22Bet"]}]}
    done = publish_recaps(state, cfg(recaps=True), client=s.client(), now=now)
    assert done == ["daily"] and len(s.uploads) == 1
    inp = s.posts[0]["variables"]["input"]
    assert inp["assets"][0]["image"]["id"] == "asset1" and "theoretical profit" in inp["text"]
