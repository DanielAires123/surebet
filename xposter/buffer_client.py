"""Minimal Buffer GraphQL client (https://developers.buffer.com) — createPost / shareNow."""

from __future__ import annotations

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
        timeout: float = 10.0,
        max_retries: int = 1,
        max_retry_after: int = 10,
        sleep: Callable[[float], None] = time.sleep,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.api_key = api_key
        self.channel_id = channel_id
        self.api_url = api_url
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_retry_after = max_retry_after
        self._sleep = sleep
        self._transport = transport

    def __repr__(self) -> str:  # never leak the key
        return f"BufferClient(channel_id={self.channel_id!r}, api_url={self.api_url!r})"

    def create_post_now(self, text: str) -> BufferResult:
        """Publish `text` immediately (mode=shareNow). Text only: no assets, no links."""
        payload = {
            "query": CREATE_POST,
            "variables": {
                "input": {
                    "text": text,
                    "channelId": self.channel_id,
                    "schedulingType": "automatic",
                    "mode": "shareNow",
                }
            },
        }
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
