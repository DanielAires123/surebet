"""Orchestration for X publishing. Failure-isolated: ``publish_pending`` never raises."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Sequence

from surebet.models import Arbitrage, ValueBet
from xposter.buffer_client import BufferClient, Outcome
from xposter.config import XConfig, load_x_config
from xposter.formatting import format_surebet, format_valuebet
from xposter.store import XStore, dedupe_key

log = logging.getLogger(__name__)

_lock = threading.Lock()  # one publisher at a time inside a process


class XPublisher:
    def __init__(
        self,
        config: XConfig,
        x_state: dict,
        *,
        client: Optional[BufferClient] = None,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        clock: Callable[[], float] = time.monotonic,
    ):
        self.cfg = config
        self.store = XStore(x_state)
        self._now = now
        self._clock = clock
        self.client = client
        self.counts = {"posted": 0, "dry_run": 0, "duplicate": 0, "skipped_limit": 0, "skipped_format": 0, "failed": 0}

    def _client(self) -> BufferClient:
        if self.client is None:
            self.client = BufferClient(
                self.cfg.api_key,
                self.cfg.channel_id,
                api_url=self.cfg.api_url,
                timeout=self.cfg.http_timeout_seconds,
                max_retries=self.cfg.max_retries,
                max_retry_after=self.cfg.max_retry_after_seconds,
            )
        return self.client

    def _eligible(self, items: Sequence[Arbitrage | ValueBet]) -> list[Arbitrage | ValueBet]:
        out = []
        for it in items:
            if isinstance(it, ValueBet) and not self.cfg.post_valuebets:
                continue  # surebets only (X_POST_VALUEBETS=false)
            out.append(it)
        return out

    def publish(self, items: Sequence[Arbitrage | ValueBet]) -> dict[str, int]:
        cfg = self.cfg
        if not cfg.enabled:
            return self.counts
        items = self._eligible(items)
        if not items:
            return self.counts  # no new bets → no Buffer request at all

        dry = cfg.dry_run
        if not dry and not cfg.has_credentials:
            log.warning("X posting enabled but BUFFER_API_KEY / BUFFER_CHANNEL_ID missing — skipped")
            return self.counts

        started = self._clock()
        now = self._now()
        self.store.prune(now)
        stop_reason: Optional[str] = None

        for it in items:
            text = format_surebet(it) if isinstance(it, Arbitrage) else format_valuebet(it)
            if text is None:
                self.counts["skipped_format"] += 1
                continue

            key = dedupe_key(it)
            if self.store.already_handled(key):
                self.counts["duplicate"] += 1
                continue

            if dry:
                self.counts["dry_run"] += 1
                log.info("[X dry-run] would post (%s chars):\n%s", len(text), text)
                continue

            now = self._now()
            if stop_reason is None:
                if self.store.suspended(now):
                    stop_reason = "suspended after a Buffer limit/429"
                elif self.store.posts_today(now) >= cfg.max_posts_per_day:
                    stop_reason = f"daily cap reached ({cfg.max_posts_per_day})"
                elif self.store.requests_last_30_days(now) >= cfg.max_requests_per_month:
                    stop_reason = f"monthly request cap reached ({cfg.max_requests_per_month})"
                elif self._clock() - started > cfg.max_seconds_per_run:
                    stop_reason = "per-run time budget exhausted"
            if stop_reason:
                self.counts["skipped_limit"] += 1
                log.warning("X post NOT published (%s): %s", stop_reason, text.replace("\n", " | "))
                continue

            self.store.reserve(key, now)
            res = self._client().create_post_now(text)
            self.store.add_requests(res.requests_made, now)
            if res.outcome == Outcome.OK:
                self.store.confirm(key, res.post_id or "", now)
                self.counts["posted"] += 1
                log.info("X post published via Buffer (id=%s)", res.post_id)
            elif res.outcome == Outcome.UNCERTAIN:
                # may exist on X → keep the reservation (prefer a miss over a duplicate)
                self.counts["failed"] += 1
                log.error("Buffer result uncertain (%s) — key kept to avoid duplicates", res.message)
            else:
                self.store.release(key)  # nothing was created
                if res.outcome in (Outcome.RATE_LIMITED, Outcome.LIMIT_REACHED):
                    wait = res.retry_after if res.outcome == Outcome.RATE_LIMITED and res.retry_after else 3600
                    self.store.suspend_until(now + timedelta(seconds=min(wait, 86400)))
                    stop_reason = f"Buffer {res.outcome.value}: {res.message}"
                    self.counts["skipped_limit"] += 1
                    log.warning("X post NOT published (%s): %s", stop_reason, text.replace("\n", " | "))
                else:
                    self.counts["failed"] += 1
                    log.error("Buffer rejected post: %s", res.message)
        log.info("X publishing summary: %s", self.counts)
        return self.counts


def publish_pending(
    x_state: dict,
    items: Sequence[Arbitrage | ValueBet],
    *,
    force_dry_run: bool = False,
    config: Optional[XConfig] = None,
    client: Optional[BufferClient] = None,
) -> dict[str, int]:
    """Entry point used by the monitor. Swallows every exception — Telegram comes first."""
    try:
        cfg = config or load_x_config()
        if not cfg.enabled:
            return {}
        if force_dry_run and not cfg.dry_run:
            from dataclasses import replace

            cfg = replace(cfg, dry_run=True)
        with _lock:
            return XPublisher(cfg, x_state, client=client).publish(items)
    except Exception:  # noqa: BLE001 — isolation is the whole point
        log.exception("X publishing failed (ignored; Telegram unaffected)")
        return {}
