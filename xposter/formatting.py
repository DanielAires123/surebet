"""Plain-text X posts (British English) built only from already-collected data."""

from __future__ import annotations

import logging
import unicodedata
from datetime import datetime, timezone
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


_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _kickoff_line(dt: Optional[datetime], decorated: bool) -> Optional[str]:
    """'🗓 9 Dec · 19:30 UTC' — the game's start as scraped (UTC), or None when unknown."""
    if dt is None:
        return None
    u = dt.astimezone(timezone.utc)
    text = f"{u.day} {_MONTHS[u.month - 1]} · {u:%H:%M} UTC"
    return ("🗓 " if decorated else "") + text


def _split_common_market(texts: list[str]) -> Optional[tuple[str, list[str]]]:
    """Hoist a market text shared by every leg: ("market", [per-leg remainder, ...]).

    Only a word-level common *suffix* of >= 3 words is hoisted, and only when it does not
    start with a number and the remainders carry no digits (i.e. they are team names).
    Otherwise None — legs then keep their full, untouched text.
    """
    if len(texts) < 2:
        return None
    words = [t.split() for t in texts]
    n = 0
    while all(len(w) > n for w in words) and len({w[-1 - n].casefold() for w in words}) == 1:
        n += 1
    while n >= 3 and any(len(w) == n for w in words):
        n -= 1
    if n < 3:
        return None
    suffix = " ".join(words[0][-n:])
    rest = [" ".join(w[:-n]) for w in words]
    if suffix[0].isdigit() or any(any(c.isdigit() for c in r) for r in rest):
        return None
    if len({r.casefold() for r in rest}) != len(rest):
        return None
    return suffix, rest


def _stake_line(arb: Arbitrage, currency: str) -> Optional[str]:
    plan = arb.stakes
    if plan is None or plan.total <= 0 or plan.profit <= 0:
        return None
    total = f"{plan.total:.0f}" if plan.total == plan.total.to_integral_value() else f"{plan.total:.2f}"
    return f"{currency}{total} staked → ~{currency}{plan.profit:.2f} locked profit"


def format_surebet(arb: Arbitrage, currency: str = "€") -> Optional[str]:
    """Surebet post, or None when it cannot be shown completely within the limit.

    Layout (decoration is dropped step by step to fit X's limit; values are never altered):

        🚨 SUREBET | 14.88%
        ⚽ Home vs Away

        Bet7 @ 3.24 → Home to win
        22Bet @ 1.78 → Away to win
        Market: <text shared by all legs>

        💶 €100 staked → ~€14.88 locked profit
        ⏱ Odds move fast. 18+
    """
    if not arb.outcomes:
        log.warning("X post skipped — surebet without outcomes (%s)", arb.event)
        return None
    event = _event(arb.event)
    if not event:
        log.warning("X post skipped — surebet without event name")
        return None
    profit = _profit(arb)
    emoji, sport_suffix = _sport_prefix(arb.sport)

    texts = [_clean(o.market_raw) or "n/a" for o in arb.outcomes]
    split = _split_common_market(texts)
    market_line: Optional[str] = None
    if split:
        market_line, texts = f"Market: {split[0]}", split[1]
    legs = [
        f"{_clean(o.bookmaker) or '?'} @ {_odds(o.odds)} → {t}" for o, t in zip(arb.outcomes, texts)
    ]
    stake = _stake_line(arb, currency)
    pct = f" | {format_percent(profit)}" if profit is not None else ""
    player = _clean((arb.raw or {}).get("player"))  # player props: the market alone does not name them

    # (decorated, blank_lines, with_stake, with_date, disclaimer) — the kick-off date is the
    # last thing dropped before the bare-bones variant
    plans = [
        (True, True, True, True, "⏱ Odds move fast. 18+"),
        (True, False, True, True, "⏱ Odds move fast. 18+"),
        (True, False, True, True, "Odds move fast. 18+"),
        (True, False, False, True, "Odds move fast. 18+"),
        (True, False, False, True, "18+"),
        (False, False, False, True, "18+"),
        (False, False, False, False, "18+"),
    ]
    variants = []
    for decorated, blanks, with_stake, with_date, disc in plans:
        head = ("🚨 " if decorated else "") + "SUREBET" + pct
        ev = (f"{emoji} " if decorated else "") + event + sport_suffix
        when = _kickoff_line(arb.event_datetime, decorated) if with_date else None
        who = [(("👤 " if decorated else "Player: ") + player)] if player else []
        blocks = [[head, ev, *who, *([when] if when else [])], [*legs, *([market_line] if market_line else [])]]
        if with_stake and stake:
            blocks.append([("💶 " if decorated else "") + stake, disc])
        else:
            blocks.append([disc])
        if blanks:
            text = "\n\n".join("\n".join(b) for b in blocks)
        else:
            text = "\n".join(line for b in blocks for line in b)
        variants.append(text)
    return _fit(variants, what=f"surebet {event}")


def _fair_odds(vb: ValueBet) -> Optional[Decimal]:
    p = vb.fair_probability
    if p is None or not (Decimal(0) < p < Decimal(1)):
        return None
    return Decimal(1) / p


def format_valuebet(vb: ValueBet) -> Optional[str]:
    """Valuebet post (not risk-free). Decoration is dropped step by step to fit X's limit.

        💎 VALUEBET | +8.50% EV
        ⚽ Team A vs Team B

        Bet365 @ 2.15 → Over 2.5 Goals
        📈 Fair odds ~1.98

        ⚠️ Not risk-free. Odds move fast. 18+
    """
    event = _event(vb.event)
    market = _clean(vb.market_raw)
    # player props: the site's "event" is the player; the real match is scraped separately
    matchup = _event((vb.raw or {}).get("matchup"))
    if matchup and matchup.casefold() != event.casefold():
        market = f"{event}: {market}"
        event = matchup
    if vb.odds is None or not market or not event:
        log.warning("X post skipped — valuebet with missing data (%s)", vb.event)
        return None
    ev = _ev(vb)
    emoji, sport_suffix = _sport_prefix(vb.sport)
    fair = _fair_odds(vb)
    book = _clean(vb.bookmaker) or "?"
    pct = f" | {format_percent(ev, signed=True)} EV" if ev is not None else ""
    leg = f"{book} @ {_odds(vb.odds)} → {market}"
    fair_line = f"Fair odds ~{fair:.2f}" if fair is not None else None

    # (decorated, blank_lines, with_fair_odds, with_date, disclaimer)
    plans = [
        (True, True, True, True, "⚠️ Not risk-free. Odds move fast. 18+"),
        (True, False, True, True, "⚠️ Not risk-free. Odds move fast. 18+"),
        (True, False, True, True, "Not risk-free. 18+"),
        (True, False, False, True, "Not risk-free. 18+"),
        (False, False, False, True, "Not risk-free. 18+"),
        (False, False, False, False, "Not risk-free. 18+"),
    ]
    variants = []
    for decorated, blanks, with_fair, with_date, disc in plans:
        head = ("💎 " if decorated else "") + "VALUEBET" + pct
        ev_line = (f"{emoji} " if decorated else "") + event + sport_suffix
        body = [leg]
        if with_fair and fair_line:
            body.append(("📈 " if decorated else "") + fair_line)
        when = _kickoff_line(vb.event_datetime, decorated) if with_date else None
        blocks = [[head, ev_line, *([when] if when else [])], body, [disc]]
        if blanks:
            text = "\n\n".join("\n".join(b) for b in blocks)
        else:
            text = "\n".join(line for b in blocks for line in b)
        variants.append(text)
    return _fit(variants, what=f"valuebet {event}")


def caption_surebet(arb: Arbitrage) -> Optional[str]:
    """Short caption used when a card image carries the details (legs, stakes, profit)."""
    event = _event(arb.event)
    if not event:
        return None
    profit = _profit(arb)
    emoji, sport_suffix = _sport_prefix(arb.sport)
    player = _clean((arb.raw or {}).get("player"))
    when = _kickoff_line(arb.event_datetime, True)
    lines = [
        "🚨 SUREBET" + (f" | {format_percent(profit)}" if profit is not None else ""),
        f"{emoji} {event}{sport_suffix}",
        *([f"👤 {player}"] if player else []),
        *([when] if when else []),
    ]
    return _fit(["\n".join(lines) + "\n\nOdds move fast. 18+", "\n".join(lines) + "\n\n18+"], what=f"caption {event}")


def caption_valuebet(vb: ValueBet) -> Optional[str]:
    event = _event(vb.event)
    player = None
    matchup = _event((vb.raw or {}).get("matchup"))
    if matchup and matchup.casefold() != event.casefold():
        player, event = event, matchup
    if not event:
        return None
    ev = _ev(vb)
    emoji, sport_suffix = _sport_prefix(vb.sport)
    when = _kickoff_line(vb.event_datetime, True)
    lines = [
        "💎 VALUEBET" + (f" | {format_percent(ev, signed=True)} EV" if ev is not None else ""),
        f"{emoji} {event}{sport_suffix}",
        *([f"👤 {_clean(player)}"] if player else []),
        *([when] if when else []),
    ]
    body = "\n".join(lines)
    return _fit([body + "\n\nNot risk-free. 18+", body], what=f"caption {event}")
