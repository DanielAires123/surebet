"""Orchestration for X publishing. Failure-isolated: ``publish_pending`` never raises."""

from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Optional, Sequence

from surebet.models import Arbitrage, ValueBet
from xposter.buffer_client import BufferClient, Outcome
from xposter.config import XConfig, load_x_config
from xposter.formatting import caption_surebet, caption_valuebet, format_surebet, format_valuebet
from xposter.images import upload_card
from xposter.recap import publish_recaps
from xposter.store import XStore, dedupe_key

log = logging.getLogger(__name__)

_lock = threading.Lock()  # one publisher at a time inside a process


def _profit(it: Arbitrage | ValueBet) -> Decimal:
    if isinstance(it, ValueBet):
        v = it.calculated_ev if it.calculated_ev is not None else it.site_overvalue
    else:
        v = it.calculated_profit if it.calculated_profit is not None else it.site_profit
    return v if v is not None else Decimal("-999")


def hourly_quota(cap: int, posted_today: int, posted_this_hour: int, now: datetime) -> int:
    """Posts of one kind allowed in the current UTC hour.

    The budget left at the start of the hour is spread evenly over the hours left in the day, so
    the cap lasts until midnight. A late start (or a quiet morning) never triggers a burst that
    "catches up" the missed hours: the unused budget is simply shared by the remaining hours.
    """
    if cap <= 0:
        return 0
    hours_left = 24 - now.astimezone(timezone.utc).hour
    before_hour = max(posted_today - posted_this_hour, 0)
    return max(1, math.ceil(max(cap - before_hour, 0) / hours_left))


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
        self.counts = {"posted": 0, "dry_run": 0, "duplicate": 0, "skipped_limit": 0, "skipped_pacing": 0, "skipped_min_profit": 0, "skipped_format": 0, "failed": 0}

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

    def _record(self, it: Arbitrage | ValueBet, kind: str, now: datetime) -> None:
        """Compact record of a published post, used only by the recaps."""
        try:
            pct = f"{_profit(it) * 100:.2f}"
            if isinstance(it, Arbitrage):
                eur = f"{it.stakes.profit:.2f}" if it.stakes is not None and it.stakes.profit > 0 else None
                books = sorted({o.bookmaker for o in it.outcomes if o.bookmaker})
            else:
                eur, books = None, [it.bookmaker] if it.bookmaker else []
            self.store.add_history(now, kind, pct, eur, books)
        except Exception:  # noqa: BLE001 — recap bookkeeping must never affect posting
            log.exception("could not record X post for recaps")

    def _send(self, it: Arbitrage | ValueBet, kind: str, key: str, text: str, now: datetime):
        """One post: card image + short caption when possible, otherwise the full text."""
        client = self._client()
        asset_id, caption = None, None
        if self.cfg.images:
            from xposter.cards import surebet_card, valuebet_card

            caption = caption_surebet(it) if isinstance(it, Arbitrage) else caption_valuebet(it)
            if caption:
                html = surebet_card(it) if isinstance(it, Arbitrage) else valuebet_card(it)
                asset_id = upload_card(client, self.cfg, self.store, html, f"{kind}-{key.split(':')[-1][:12]}", now)
        if not asset_id:
            res = client.create_post_now(text)
            self.store.add_requests(res.requests_made, now)
            return res
        res = client.create_post_now(caption, asset_id=asset_id, alt_text=text)
        self.store.add_requests(res.requests_made, now)
        if res.outcome == Outcome.REJECTED:  # nothing was created → same bet, text only
            log.warning("Buffer rejected the card post (%s) — retrying text only", res.message)
            res = client.create_post_now(text)
            self.store.add_requests(res.requests_made, now)
        return res

    def _eligible(self, items: Sequence[Arbitrage | ValueBet]) -> list[Arbitrage | ValueBet]:
        out = []
        for it in items:
            if isinstance(it, ValueBet):
                allowed = self.cfg.valuebet_filters
                if not ({it.filter_id.casefold(), it.filter_name.casefold()} & set(allowed)):
                    continue  # only the filters listed in X_VALUEBET_FILTERS
            out.append(it)
        return out

    def publish(self, items: Sequence[Arbitrage | ValueBet]) -> dict[str, int]:
        cfg = self.cfg
        if not cfg.enabled:
            return self.counts
        # surebets first, then valuebets; best opportunity first inside each kind so the
        # paced budget always goes to the highest profit / EV
        eligible = self._eligible(items)
        items = sorted((i for i in eligible if isinstance(i, Arbitrage)), key=_profit, reverse=True) + sorted(
            (i for i in eligible if isinstance(i, ValueBet)), key=_profit, reverse=True
        )
        if not items:
            log.info("X publishing: no new bets to post this run (no Buffer request made)")
            return self.counts  # no new bets → no Buffer request at all
        log.info(
            "X publishing: %s candidate(s), mode=%s, credentials=%s",
            len(items), "DRY-RUN" if cfg.dry_run else "LIVE", "yes" if cfg.has_credentials else "NO",
        )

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

            kind = "surebet" if isinstance(it, Arbitrage) else "valuebet"
            kind_cap = cfg.max_surebets_per_day if kind == "surebet" else cfg.max_valuebets_per_day

            if kind == "surebet" and cfg.min_profit_pct > 0 and _profit(it) * 100 < cfg.min_profit_pct:
                self.counts["skipped_min_profit"] += 1
                continue

            key = dedupe_key(it)
            if self.store.already_handled(key):
                self.counts["duplicate"] += 1
                continue

            if dry:
                self.counts["dry_run"] += 1
                log.info("[X dry-run] would post (%s chars%s):\n%s", len(text), ", card image attached" if cfg.images else "", text)
                continue

            now = self._now()
            if stop_reason is None:
                if self.store.suspended(now):
                    stop_reason = "suspended after a Buffer limit/429"
                elif self.store.posts_today(now) >= cfg.max_posts_per_day:
                    stop_reason = f"daily cap reached ({cfg.max_posts_per_day})"
                elif self.store.posts_today(now, kind) >= kind_cap:
                    # kind-specific cap: does not stop the other kind
                    self.counts["skipped_limit"] += 1
                    log.warning("X post NOT published (%s daily cap %s): %s", kind, kind_cap, text.replace("\n", " | "))
                    continue
                elif self.store.requests_last_30_days(now) >= cfg.max_requests_per_month:
                    stop_reason = f"monthly request cap reached ({cfg.max_requests_per_month})"
                elif self._clock() - started > cfg.max_seconds_per_run:
                    stop_reason = "per-run time budget exhausted"
            if (
                stop_reason is None
                and cfg.pacing
                and self.store.posts_in_hour(now, kind)
                >= hourly_quota(kind_cap, self.store.posts_today(now, kind), self.store.posts_in_hour(now, kind), now)
            ):
                # not a hard stop: the next hour gets a fresh share; stale odds are never recovered
                self.counts["skipped_pacing"] += 1
                log.info("X post NOT published (pacing): %s", text.replace("\n", " | "))
                continue
            if stop_reason:
                self.counts["skipped_limit"] += 1
                log.warning("X post NOT published (%s): %s", stop_reason, text.replace("\n", " | "))
                continue

            self.store.reserve(key, now)
            res = self._send(it, kind, key, text, now)
            if res.outcome == Outcome.OK:
                self.store.confirm(key, res.post_id or "", now, kind)
                self._record(it, kind, now)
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
            log.info("X publishing: disabled (set X_POSTING_ENABLED=true to enable)")
            return {}
        if force_dry_run and not cfg.dry_run:
            from dataclasses import replace

            cfg = replace(cfg, dry_run=True)
        with _lock:
            counts = XPublisher(cfg, x_state, client=client).publish(items)
            try:
                publish_recaps(x_state, cfg, client=client)
            except Exception:  # noqa: BLE001
                log.exception("X recap failed (ignored; Telegram unaffected)")
            return counts
    except Exception:  # noqa: BLE001 — isolation is the whole point
        log.exception("X publishing failed (ignored; Telegram unaffected)")
        return {}
