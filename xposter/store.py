"""Persistent X state: dedupe keys + request/post counters.

Lives inside ``data/state.json`` (published to the ``bot-state`` branch by the existing
workflow) under the ``x_publisher`` key, so it survives temporary GitHub runners without
touching the Telegram dedupe data.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from surebet.deduplication import _sha
from surebet.models import Arbitrage, ValueBet

POSTED_TTL = timedelta(days=3)
COUNTER_TTL_DAYS = 35


def _day(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-%d")


def dedupe_key(item: Arbitrage | ValueBet) -> str:
    """Same opportunity AND same odds → same key (event/market/period/selection/bookmaker)."""
    if isinstance(item, Arbitrage):
        base = item.content_hash or _sha(
            item.event_id or item.event or "",
            item.market_type or "",
            item.period or "",
            *sorted(f"{o.bookmaker}|{o.market_raw}" for o in item.outcomes),
        )
        odds = ",".join(sorted(f"{o.odds:.2f}" for o in item.outcomes))
        return "surebet:" + hashlib.sha256(f"{base}|{odds}".encode()).hexdigest()[:32]
    base = item.content_hash or _sha(
        item.event_id or item.event or "",
        item.bookmaker or "",
        item.market_raw or "",
        item.period or "",
        item.selection or "",
    )
    odds = "" if item.odds is None else f"{Decimal(item.odds):.2f}"
    return "valuebet:" + hashlib.sha256(f"{base}|{odds}".encode()).hexdigest()[:32]


class XStore:
    """Thin wrapper over the plain dict kept in StateStore.x_state."""

    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.data.setdefault("posted", {})
        self.data.setdefault("requests", {})
        self.data.setdefault("posts", {})
        self.data.setdefault("posts_by_kind", {})
        self.data.setdefault("history", [])  # one compact record per published post (for recaps)
        self.data.setdefault("suspended_until", None)

    # --- dedupe -----------------------------------------------------------------------
    def already_handled(self, key: str) -> bool:
        return key in self.data["posted"]

    def reserve(self, key: str, now: datetime, status: str = "pending") -> None:
        """Mark BEFORE sending so a crash/timeout/second publisher can never double-post."""
        self.data["posted"][key] = {"at": now.isoformat(), "status": status, "id": None}

    def confirm(self, key: str, post_id: str, now: datetime, kind: str = "surebet") -> None:
        self.data["posted"][key] = {"at": now.isoformat(), "status": "ok", "id": post_id}
        d = _day(now)
        self.data["posts"][d] = int(self.data["posts"].get(d, 0)) + 1
        by_kind = self.data["posts_by_kind"].setdefault(d, {})
        by_kind[kind] = int(by_kind.get(kind, 0)) + 1

    def add_history(self, now: datetime, kind: str, pct: str, eur: Optional[str], books: list[str]) -> None:
        self.data["history"].append({"at": now.isoformat(), "kind": kind, "pct": pct, "eur": eur, "books": books})

    def release(self, key: str) -> None:
        """Nothing reached Buffer (rejected/limit) → allow a later run to try again."""
        self.data["posted"].pop(key, None)

    # --- counters ---------------------------------------------------------------------
    def add_requests(self, n: int, now: datetime) -> None:
        d = _day(now)
        self.data["requests"][d] = int(self.data["requests"].get(d, 0)) + n

    def posts_today(self, now: datetime, kind: Optional[str] = None) -> int:
        if kind is None:
            return int(self.data["posts"].get(_day(now), 0))
        return int(self.data["posts_by_kind"].get(_day(now), {}).get(kind, 0))

    def posts_in_hour(self, now: datetime, kind: str) -> int:
        """Posts of `kind` published in the current UTC hour (from the history kept for recaps)."""
        hour = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")
        n = 0
        for r in self.data["history"]:
            try:
                if r.get("kind") == kind and datetime.fromisoformat(r["at"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H") == hour:
                    n += 1
            except (KeyError, ValueError, TypeError):
                continue
        return n

    def requests_last_30_days(self, now: datetime) -> int:
        cutoff = _day(now - timedelta(days=29))
        return sum(int(v) for d, v in self.data["requests"].items() if d >= cutoff)

    # --- suspension -------------------------------------------------------------------
    def suspended(self, now: datetime) -> bool:
        raw = self.data.get("suspended_until")
        if not raw:
            return False
        try:
            return datetime.fromisoformat(raw) > now
        except ValueError:
            return False

    def suspend_until(self, until: datetime) -> None:
        self.data["suspended_until"] = until.isoformat()

    def images_suspended(self, now: datetime) -> bool:
        """Image uploads paused (missing scope / upload rate limit) — posts go out text-only."""
        raw = self.data.get("images_suspended_until")
        try:
            return bool(raw) and datetime.fromisoformat(raw) > now
        except ValueError:
            return False

    def suspend_images(self, until: datetime) -> None:
        self.data["images_suspended_until"] = until.isoformat()

    # --- housekeeping -----------------------------------------------------------------
    def prune(self, now: datetime) -> None:
        cutoff = now - POSTED_TTL
        for k, v in list(self.data["posted"].items()):
            try:
                if datetime.fromisoformat(v["at"]) < cutoff:
                    del self.data["posted"][k]
            except (KeyError, ValueError, TypeError):
                del self.data["posted"][k]
        hist_cutoff = now - timedelta(days=COUNTER_TTL_DAYS)
        kept = []
        for r in self.data["history"]:
            try:
                if datetime.fromisoformat(r["at"]) >= hist_cutoff:
                    kept.append(r)
            except (KeyError, ValueError, TypeError):
                pass
        self.data["history"] = kept
        recaps = self.data.get("recaps", {})
        for k in list(recaps):
            if k.split(":", 1)[-1] < _day(now - timedelta(days=COUNTER_TTL_DAYS)):
                del recaps[k]
        keep = _day(now - timedelta(days=COUNTER_TTL_DAYS))
        for bucket in ("requests", "posts", "posts_by_kind"):
            for d in list(self.data[bucket]):
                if d < keep:
                    del self.data[bucket][d]
