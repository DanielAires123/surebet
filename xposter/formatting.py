"""Plain-text X posts (British English) built only from already-collected data."""

from __future__ import annotations

import logging
import unicodedata
from decimal import Decimal
from typing import Optional

from surebet.models import Arbitrage, ValueBet
from surebet.percent import format_percent

log = logging.getLogger(__name__)

X_POST_MAX = 280  # X Free; Buffer counts with X's weighted rules

_DISCLAIMERS = ("Odds subject to change. 18+", "Odds may change. 18+", "18+")

_SPORT_EMOJI = (
    (("futebol", "football", "soccer"), "⚽"),
    (("basquet", "basket"), "🏀"),
    (("ténis", "tenis", "tennis"), "🎾"),
    (("esports", "e-sports", "cs2", "counter", "dota", "league of legends", "valorant"), "🎮"),
    (("hóquei", "hoquei", "hockey"), "🏒"),
    (("andebol", "handball"), "🤾"),
    (("voleibol", "volleyball", "vólei"), "🏐"),
    (("basebol", "baseball"), "⚾"),
    (("rugby",), "🏉"),
    (("futebol americano", "american football"), "🏈"),
    (("ténis de mesa", "table tennis"), "🏓"),
    (("badminton",), "🏸"),
    (("mma", "boxe", "boxing"), "🥊"),
    (("dardos", "darts"), "🎯"),
    (("snooker", "sinuca"), "🎱"),
)


def x_weighted_length(text: str) -> int:
    """X's weighted length: most Latin text = 1, emoji and CJK etc. = 2, newline = 1."""
    total = 0
    for ch in text:
        cp = ord(ch)
        if (
            cp <= 4351
            or 8192 <= cp <= 8205
            or 8208 <= cp <= 8223
            or 8242 <= cp <= 8247
        ):
            total += 1
        else:
            total += 2
        # combining marks / variation selectors / ZWJ add nothing extra visually, but X
        # still counts them; keep the conservative (higher) count.
    return total


def _sport_prefix(sport: Optional[str]) -> tuple[str, str]:
    """Returns (emoji, suffix) — suffix names the sport only when the emoji is generic."""
    if sport:
        low = sport.casefold()
        # check the more specific entries first
        for keys, emoji in sorted(_SPORT_EMOJI, key=lambda e: -max(len(k) for k in e[0])):
            if any(k in low for k in keys):
                return emoji, ""
        return "🏅", f" ({sport})"
    return "🏅", ""


def _event(name: Optional[str]) -> str:
    return (name or "").replace(" – ", " vs ").replace(" - ", " vs ").strip()


def _odds(value: Decimal) -> str:
    return f"{value:.2f}"


def _profit(arb: Arbitrage) -> Optional[Decimal]:
    return arb.calculated_profit if arb.calculated_profit is not None else arb.site_profit


def _ev(vb: ValueBet) -> Optional[Decimal]:
    return vb.calculated_ev if vb.calculated_ev is not None else vb.site_overvalue


def _clean(text: Optional[str]) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").split())


def _fit(variants: list[str], *, what: str) -> Optional[str]:
    """First variant within the X limit. Values are never altered — only decoration."""
    for text in variants:
        if x_weighted_length(text) <= X_POST_MAX:
            return text
    log.warning("X post skipped — does not fit %s weighted chars (%s)", X_POST_MAX, what)
    return None


def format_surebet(arb: Arbitrage) -> Optional[str]:
    """Surebet post, or None when it cannot be shown completely within the limit."""
    if not arb.outcomes:
        log.warning("X post skipped — surebet without outcomes (%s)", arb.event)
        return None
    profit = _profit(arb)
    emoji, sport_suffix = _sport_prefix(arb.sport)
    event = _event(arb.event)
    if not event:
        log.warning("X post skipped — surebet without event name")
        return None

    legs = [
        f"{_clean(o.bookmaker) or '?'}: {_clean(o.market_raw) or 'n/a'} @ {_odds(o.odds)}"
        for o in arb.outcomes
    ]
    head = "🚨 SUREBET" + (f" | {format_percent(profit)}" if profit is not None else "")
    short_head = "SUREBET" + (f" | {format_percent(profit)}" if profit is not None else "")

    variants = []
    for disc in _DISCLAIMERS:
        variants.append("\n".join([head, f"{emoji} {event}{sport_suffix}", *legs, disc]))
    for disc in _DISCLAIMERS:  # decoration-free fallback
        variants.append("\n".join([short_head, f"{event}{sport_suffix}", *legs, disc]))
    return _fit(variants, what=f"surebet {event}")


def format_valuebet(vb: ValueBet) -> Optional[str]:
    if vb.odds is None or not _clean(vb.market_raw) or not _event(vb.event):
        log.warning("X post skipped — valuebet with missing data (%s)", vb.event)
        return None
    ev = _ev(vb)
    emoji, sport_suffix = _sport_prefix(vb.sport)
    event = _event(vb.event)
    head = "💎 VALUEBET" + (f" | {format_percent(ev, signed=True)} EV" if ev is not None else "")
    short_head = "VALUEBET" + (f" | {format_percent(ev, signed=True)} EV" if ev is not None else "")
    body = [f"Market: {_clean(vb.market_raw)}"]
    if vb.bookmaker:
        body.append(f"Bookmaker: {_clean(vb.bookmaker)}")
    body.append(f"Odds: {_odds(vb.odds)}")

    variants = []
    for disc in _DISCLAIMERS:
        variants.append("\n".join([head, f"{emoji} {event}{sport_suffix}", *body, disc]))
    for disc in _DISCLAIMERS:
        variants.append("\n".join([short_head, f"{event}{sport_suffix}", *body, disc]))
    return _fit(variants, what=f"valuebet {event}")
