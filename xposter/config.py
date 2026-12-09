"""X publishing configuration (environment only — no secrets in code)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class XConfig:
    enabled: bool = False  # X_POSTING_ENABLED — off by default
    dry_run: bool = True  # X_DRY_RUN — on by default
    api_key: str = ""  # BUFFER_API_KEY (GitHub Secret)
    channel_id: str = ""  # BUFFER_CHANNEL_ID (GitHub Secret)
    api_url: str = "https://api.buffer.com"
    images: bool = False  # X_IMAGES — attach a rendered card (uploaded to Buffer); env default is on
    organization_id: str = ""  # BUFFER_ORGANIZATION_ID — optional, looked up (and cached) when empty
    # Buffer Free: 1,000 requests / 30 days with one channel. Keep a safety margin.
    max_posts_per_day: int = 30  # total, all kinds
    max_surebets_per_day: int = 20
    max_valuebets_per_day: int = 10
    max_requests_per_month: int = 900
    valuebet_filters: tuple[str, ...] = ()  # X_VALUEBET_FILTERS — filter ids/names allowed on X
    recaps: bool = True  # X_RECAPS — daily/weekly/monthly summaries
    recap_hour_utc: int = 22  # X_RECAP_HOUR_UTC
    recap_reserved_requests: int = 60  # extra monthly requests kept for recaps (~35 needed)
    pacing: bool = True  # X_PACING — per-hour quota: remaining daily budget / hours left (no catch-up bursts)
    min_profit_pct: Decimal = Decimal("0")  # X_MIN_PROFIT — optional floor, percent points (0 = off)
    http_timeout_seconds: float = 10.0
    max_retries: int = 1  # retries on HTTP 429 with a short Retry-After only
    max_retry_after_seconds: int = 10
    max_seconds_per_run: float = 60.0  # hard cap on time spent on X in one run

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_key and self.channel_id)


def _dec(name: str, default: str) -> Decimal:
    try:
        return Decimal(os.getenv(name, "").strip() or default)
    except InvalidOperation:
        return Decimal(default)


def load_x_config() -> XConfig:
    return XConfig(
        enabled=_bool("X_POSTING_ENABLED", False),
        dry_run=_bool("X_DRY_RUN", True),
        api_key=os.getenv("BUFFER_API_KEY", "").strip(),
        channel_id=os.getenv("BUFFER_CHANNEL_ID", "").strip(),
        api_url=os.getenv("BUFFER_API_URL", "https://api.buffer.com").strip().rstrip("/")
        or "https://api.buffer.com",
        images=_bool("X_IMAGES", True),
        organization_id=os.getenv("BUFFER_ORGANIZATION_ID", "").strip(),
        max_posts_per_day=_int("X_MAX_POSTS_PER_DAY", 30),
        max_surebets_per_day=_int("X_MAX_SUREBETS_PER_DAY", 20),
        max_valuebets_per_day=_int("X_MAX_VALUEBETS_PER_DAY", 10),
        max_requests_per_month=_int("X_MAX_API_REQUESTS_PER_MONTH", 900),
        valuebet_filters=tuple(
            f.strip().casefold() for f in os.getenv("X_VALUEBET_FILTERS", "").split(",") if f.strip()
        ),
        recaps=_bool("X_RECAPS", True),
        recap_hour_utc=_int("X_RECAP_HOUR_UTC", 22),
        pacing=_bool("X_PACING", True),
        min_profit_pct=_dec("X_MIN_PROFIT", "0"),
        http_timeout_seconds=_float("X_HTTP_TIMEOUT_SECONDS", 10.0),
        max_seconds_per_run=_float("X_MAX_SECONDS_PER_RUN", 60.0),
    )
