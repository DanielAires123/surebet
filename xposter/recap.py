"""Daily / weekly / monthly X recaps, built only from what was actually posted.

Runs inside the normal monitor run (no extra workflow, no extra state race): the first
run at or after ``recap_hour_utc`` (22:00 UTC) posts the day's recap; on Sundays also the
weekly one; on the last day of the month also the monthly one. Each is posted once
(keyed in ``x_publisher.recaps``). Figures are *theoretical* and say so.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from xposter.buffer_client import BufferClient, Outcome
from xposter.config import XConfig
from xposter.formatting import X_POST_MAX, x_weighted_length
from xposter.images import upload_card
from xposter.store import XStore

log = logging.getLogger(__name__)

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DISCLAIMER = "Theoretical figures. Odds move fast. 18+"


def _dm(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}"


def summarize(records: list[dict], start: date, end: date) -> dict:
    sb, vb, books, per_day = [], [], Counter(), Counter()
    for r in records:
        try:
            day = datetime.fromisoformat(r["at"]).astimezone(timezone.utc).date()
        except (KeyError, ValueError):
            continue
        if not (start <= day <= end):
            continue
        per_day[day] += 1
        if r.get("kind") == "valuebet":
            vb.append(Decimal(r["pct"]))
        else:
            sb.append((Decimal(r["pct"]), Decimal(r["eur"]) if r.get("eur") else None))
        for b in r.get("books") or []:
            books[b] += 1
    eur = [e for _, e in sb if e is not None]
    return {
        "sb_n": len(sb),
        "sb_avg": (sum(p for p, _ in sb) / len(sb)) if sb else None,
        "sb_best": max((p for p, _ in sb), default=None),
        "sb_eur": sum(eur) if eur else None,
        "vb_n": len(vb),
        "vb_avg": (sum(vb) / len(vb)) if vb else None,
        "books": [b for b, _ in books.most_common(3)],
        "best_day": per_day.most_common(1)[0] if per_day else None,
    }


def _n(word: str, n: int) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _period(kind: str, today: date) -> tuple[date, str]:
    if kind == "daily":
        return today, f"DAILY RECAP | {_dm(today)}"
    if kind == "weekly":
        start = today - timedelta(days=6)
        return start, f"WEEKLY RECAP | {_dm(start)}–{_dm(today)}"
    return today.replace(day=1), f"MONTHLY RECAP | {MONTHS[today.month - 1]} {today.year}"


def build_recap(kind: str, today: date, records: list[dict]) -> Optional[str]:
    """Recap text, or None when nothing was posted in the period."""
    start, label = _period(kind, today)
    s = summarize(records, start, today)
    if s["sb_n"] + s["vb_n"] == 0:
        return None

    body: list[str] = []
    if s["sb_n"]:
        body.append(f"🚨 {_n('surebet', s['sb_n'])} posted")
        body.append(f"Avg profit {s['sb_avg']:.1f}% · Best {s['sb_best']:.2f}%")
    if s["vb_n"]:
        body.append(f"💎 {_n('valuebet', s['vb_n'])} · Avg EV {s['vb_avg']:+.1f}%")
    extras: list[str] = []
    if kind != "daily":
        if s["books"]:
            extras.append("🏦 Most seen: " + ", ".join(s["books"]))
        if s["best_day"]:
            d, n = s["best_day"]
            extras.append(f"📅 Busiest day: {DAYS[d.weekday()]} {_dm(d)} ({n} posts)")
    eur = (
        f"💶 €100 on every surebet → ~€{s['sb_eur']:.0f} theoretical profit"
        if s["sb_eur"] is not None and s["sb_eur"] > 0
        else None
    )

    def join(head: str, body_lines: list[str], extra_lines: list[str], eur_line: Optional[str], disc: str) -> str:
        parts = ["\n".join([head, *body_lines, *extra_lines])]
        tail = [x for x in (eur_line, disc) if x]
        parts.append("\n".join(tail))
        return "\n\n".join(parts)

    plain = lambda lines: [l.split(" ", 1)[1] if l[:1] in "🚨💎🏦📅" else l for l in lines]
    variants = [
        join("📊 " + label, body, extras, eur, "⚠️ " + DISCLAIMER),
        join("📊 " + label, body, extras[:1], eur, "⚠️ " + DISCLAIMER),
        join("📊 " + label, body, [], eur, "⚠️ " + DISCLAIMER),
        join("📊 " + label, body, [], eur, DISCLAIMER),
        join(label, plain(body), [], None, "18+"),
    ]
    for text in variants:
        if x_weighted_length(text) <= X_POST_MAX:
            return text
    log.warning("X recap skipped — does not fit %s weighted chars (%s)", X_POST_MAX, kind)
    return None


def build_recap_caption(kind: str, today: date, records: list[dict]) -> Optional[str]:
    """Short caption for the recap card (the card itself carries the numbers)."""
    start, label = _period(kind, today)
    s = summarize(records, start, today)
    if s["sb_n"] + s["vb_n"] == 0:
        return None
    lines = ["📊 " + label]
    if s["sb_eur"] is not None and s["sb_eur"] > 0:
        lines.append(f"💶 €100 on every surebet → ~€{s['sb_eur']:.0f} theoretical profit")
    text = "\n".join(lines) + "\n\nTheoretical figures. 18+"
    return text if x_weighted_length(text) <= X_POST_MAX else "📊 " + label + "\n\n18+"


def due_recaps(now: datetime) -> list[tuple[str, str]]:
    """[(kind, dedupe key)] for the recaps that belong to `now` (UTC)."""
    today = now.date()
    out = [("daily", f"daily:{today.isoformat()}")]
    if today.weekday() == 6:
        out.append(("weekly", f"weekly:{today.isoformat()}"))
    if (today + timedelta(days=1)).day == 1:
        out.append(("monthly", f"monthly:{today.isoformat()}"))
    return out


def _send_recap(client, cfg, store, kind, now, text, records):
    """Recap card + short caption when possible; the full text otherwise (and as fallback)."""
    asset_id, caption = None, None
    if cfg.images:
        from xposter.cards import recap_card

        caption = build_recap_caption(kind, now.date(), records)
        html = recap_card(kind, now.date(), records) if caption else None
        if html:
            asset_id = upload_card(client, cfg, store, html, f"recap-{kind}-{now.date().isoformat()}", now)
    if not asset_id:
        res = client.create_post_now(text)
        store.add_requests(res.requests_made, now)
        return res
    res = client.create_post_now(caption, asset_id=asset_id, alt_text=text)
    store.add_requests(res.requests_made, now)
    if res.outcome == Outcome.REJECTED:
        log.warning("Buffer rejected the recap card (%s) — retrying text only", res.message)
        res = client.create_post_now(text)
        store.add_requests(res.requests_made, now)
    return res


def publish_recaps(
    x_state: dict,
    cfg: XConfig,
    *,
    client: Optional[BufferClient] = None,
    now: Optional[datetime] = None,
) -> list[str]:
    """Post whichever recaps are due and not yet posted. Returns the kinds posted/logged."""
    if not (cfg.enabled and cfg.recaps):
        return []
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if now.hour < cfg.recap_hour_utc:
        return []
    store = XStore(x_state)
    recaps = store.data.setdefault("recaps", {})
    done: list[str] = []
    for kind, key in due_recaps(now):
        if key in recaps:
            continue
        text = build_recap(kind, now.date(), store.data.get("history", []))
        if text is None:
            recaps[key] = "nothing-to-report"
            continue
        if cfg.dry_run:
            log.info("[X dry-run] would post %s recap (%s chars):\n%s", kind, x_weighted_length(text), text)
            done.append(kind)
            continue
        if not cfg.has_credentials:
            log.warning("X recap skipped — Buffer credentials missing")
            return done
        if store.suspended(now):
            log.warning("X recap NOT published (suspended after a Buffer limit/429): %s", kind)
            return done
        if store.requests_last_30_days(now) >= cfg.max_requests_per_month + cfg.recap_reserved_requests:
            recaps[key] = "skipped-request-budget"
            log.warning("X recap NOT published (monthly request budget): %s", kind)
            continue
        recaps[key] = "pending"  # reserve first: never double-post a recap
        client = client or BufferClient(
            cfg.api_key,
            cfg.channel_id,
            api_url=cfg.api_url,
            timeout=cfg.http_timeout_seconds,
            max_retries=cfg.max_retries,
            max_retry_after=cfg.max_retry_after_seconds,
        )
        res = _send_recap(client, cfg, store, kind, now, text, store.data.get("history", []))
        if res.outcome == Outcome.OK:
            recaps[key] = now.isoformat()
            done.append(kind)
            log.info("X %s recap published via Buffer (id=%s)", kind, res.post_id)
        elif res.outcome == Outcome.UNCERTAIN:
            log.error("Buffer result uncertain for %s recap (%s) — kept to avoid duplicates", kind, res.message)
        else:
            recaps.pop(key, None)  # nothing created → a later run this evening retries
            if res.outcome in (Outcome.RATE_LIMITED, Outcome.LIMIT_REACHED):
                wait = res.retry_after if res.outcome == Outcome.RATE_LIMITED and res.retry_after else 3600
                store.suspend_until(now + timedelta(seconds=min(wait, 86400)))
                return done
            log.error("Buffer rejected %s recap: %s", kind, res.message)
    return done
