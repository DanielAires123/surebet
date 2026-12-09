"""Minimal Buffer GraphQL client (https://developers.buffer.com) — createPost / shareNow."""

from __future__ import annotations

import base64
import logging
import re
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Optional

import httpx

log = logging.getLogger(__name__)

CREATE_POST = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    ... on PostActionSuccess { post { id } }
    ... on MutationError { __typename message }
  }
}
""".strip()


ORGANIZATIONS = "query { account { organizations { id } } }"
UPLOAD_URL = "https://uploads.buffer.com/uploads"


class Outcome(str, Enum):
    OK = "ok"
    RATE_LIMITED = "rate_limited"  # 429 — nothing was created
    LIMIT_REACHED = "limit_reached"  # Buffer plan/queue limit — nothing was created
    REJECTED = "rejected"  # validation / auth / channel error — nothing was created
    UNCERTAIN = "uncertain"  # request may have reached Buffer (timeout / 5xx) — NEVER retried


@dataclass
class BufferResult:
    outcome: Outcome
    post_id: Optional[str] = None
    message: str = ""
    retry_after: Optional[int] = None
    requests_made: int = 0  # HTTP requests actually sent (for the persistent counter)


@dataclass
class UploadResult:
    ok: bool
    asset_id: Optional[str] = None
    message: str = ""
    status: int = 0
    retry_after: Optional[int] = None


def _retry_after(resp: httpx.Response) -> Optional[int]:
    raw = resp.headers.get("retry-after")
    if raw and raw.strip().isdigit():
        return int(raw.strip())
    m = re.search(r"\bt=(\d+)", resp.headers.get("ratelimit", ""))
    return int(m.group(1)) if m else None


class BufferClient:
    def __init__(
        self,
        api_key: str,
        channel_id: str,
        *,
        api_url: str = "https://api.buffer.com",
        upload_url: str = UPLOAD_URL,
        timeout: float = 10.0,
        max_retries: int = 1,
        max_retry_after: int = 10,
        sleep: Callable[[float], None] = time.sleep,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.api_key = api_key
        self.channel_id = channel_id
        self.api_url = api_url
        self.upload_url = upload_url
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_retry_after = max_retry_after
        self._sleep = sleep
        self._transport = transport

    def __repr__(self) -> str:  # never leak the key
        return f"BufferClient(channel_id={self.channel_id!r}, api_url={self.api_url!r})"

    def get_organization_id(self) -> tuple[Optional[str], int]:
        """(first organization id | None, HTTP requests made). Callers cache the id."""
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                resp = client.post(self.api_url, json={"query": ORGANIZATIONS}, headers=headers)
            orgs = ((resp.json().get("data") or {}).get("account") or {}).get("organizations") or []
            return (str(orgs[0]["id"]) if orgs else None), 1
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            return None, 1

    def upload_image(self, png: bytes, filename: str, organization_id: str) -> UploadResult:
        """Upload image bytes to Buffer (tus, single request) and return the asset id.

        Buffer stores the file itself — nothing is hosted by us. Uploads have their own limits
        (30/min, 300/h) and do not count against the API request limits. No retries: a failure
        only means this post goes out without an image.
        """
        b64 = lambda v: base64.b64encode(v.encode()).decode()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(png)),
            "Upload-Metadata": f"filename {b64(filename)},organizationId {b64(organization_id)}",
        }
        try:
            with httpx.Client(timeout=max(self.timeout, 20.0), transport=self._transport) as client:
                resp = client.post(self.upload_url, content=png, headers=headers)
        except httpx.HTTPError as e:
            return UploadResult(False, message=f"network error: {type(e).__name__}")
        if resp.status_code == 429:
            return UploadResult(False, message="HTTP 429", status=429, retry_after=_retry_after(resp))
        if resp.status_code in (401, 403):
            return UploadResult(False, message=f"HTTP {resp.status_code} (API key needs the assets:write scope)", status=resp.status_code)
        if resp.status_code not in (200, 201):
            return UploadResult(False, message=f"HTTP {resp.status_code}", status=resp.status_code)
        try:
            body = resp.json()
        except ValueError:
            return UploadResult(False, message="invalid JSON from upload service", status=resp.status_code)
        if body.get("id") and body.get("status", "ready") == "ready":
            return UploadResult(True, asset_id=str(body["id"]), status=resp.status_code)
        return UploadResult(False, message=f"asset not ready ({body.get('status')})", status=resp.status_code)

    def create_post_now(self, text: str, *, asset_id: Optional[str] = None, alt_text: Optional[str] = None) -> BufferResult:
        """Publish `text` immediately (mode=shareNow), optionally with one uploaded image (by asset id)."""
        post_input: dict[str, Any] = {
            "text": text,
            "channelId": self.channel_id,
            "schedulingType": "automatic",
            "mode": "shareNow",
        }
        if asset_id:
            image: dict[str, Any] = {"id": asset_id}
            if alt_text:
                image["metadata"] = {"altText": alt_text[:1000]}
            post_input["assets"] = [{"image": image}]
        payload = {"query": CREATE_POST, "variables": {"input": post_input}}
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        made = 0
        attempt = 0
        while True:
            made += 1
            try:
                with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                    resp = client.post(self.api_url, json=payload, headers=headers)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                # Never connected → the request cannot have created a post. Safe, but not retried
                # automatically either: next run decides (the key is not marked as posted).
                return BufferResult(Outcome.REJECTED, message=f"connect error: {type(e).__name__}", requests_made=made)
            except httpx.HTTPError as e:
                # sent but no (complete) answer: the post may exist → treat as uncertain
                return BufferResult(Outcome.UNCERTAIN, message=f"network error: {type(e).__name__}", requests_made=made)

            if resp.status_code == 429:
                wait = _retry_after(resp)
                if attempt < self.max_retries and wait is not None and wait <= self.max_retry_after:
                    attempt += 1
                    log.warning("Buffer 429 — retrying in %ss", wait)
                    self._sleep(wait)
                    continue
                return BufferResult(Outcome.RATE_LIMITED, message="HTTP 429", retry_after=wait, requests_made=made)

            if resp.status_code >= 500:
                return BufferResult(Outcome.UNCERTAIN, message=f"HTTP {resp.status_code}", requests_made=made)
            if resp.status_code in (401, 403):
                return BufferResult(Outcome.REJECTED, message=f"HTTP {resp.status_code} (check BUFFER_API_KEY)", requests_made=made)
            if resp.status_code >= 400:
                return BufferResult(Outcome.REJECTED, message=f"HTTP {resp.status_code}", requests_made=made)

            try:
                body: dict[str, Any] = resp.json()
            except ValueError:
                return BufferResult(Outcome.UNCERTAIN, message="invalid JSON from Buffer", requests_made=made)
            return self._parse(body, made)

    @staticmethod
    def _parse(body: dict[str, Any], made: int) -> BufferResult:
        errors = body.get("errors") or []
        if errors:
            ext = (errors[0].get("extensions") or {})
            code = ext.get("code", "")
            msg = f"{code}: {str(errors[0].get('message', ''))[:200]}"
            if code == "RATE_LIMIT_EXCEEDED":
                return BufferResult(Outcome.RATE_LIMITED, message=msg, requests_made=made)
            if code == "UNEXPECTED":
                return BufferResult(Outcome.UNCERTAIN, message=msg, requests_made=made)
            return BufferResult(Outcome.REJECTED, message=msg, requests_made=made)
        data = (body.get("data") or {}).get("createPost") or {}
        post = data.get("post")
        if post and post.get("id"):
            return BufferResult(Outcome.OK, post_id=str(post["id"]), requests_made=made)
        message = str(data.get("message") or "no post returned")[:200]
        typename = data.get("__typename") or ""
        if typename == "LimitReachedError" or "limit" in message.lower():
            return BufferResult(Outcome.LIMIT_REACHED, message=message, requests_made=made)
        return BufferResult(Outcome.REJECTED, message=message, requests_made=made)
