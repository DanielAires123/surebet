"""Reusable HTML building blocks shared by every card template."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html import escape
from typing import Optional

from xposter.cards import tokens as T

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# 24x24 stroke icons (minimal, one visual language)
_ICONS = {
    "football": "<circle cx='12' cy='12' r='9'/><path d='M12 8.2l3.2 2.3-1.2 3.7h-4l-1.2-3.7z'/><path d='M12 8.2V3.2M15.2 10.5l4.6-1.6M14 14.2l2.8 3.9M10 14.2l-2.8 3.9M8.8 10.5L4.2 8.9'/>",
    "basketball": "<circle cx='12' cy='12' r='9'/><path d='M12 3v18M3 12h18M5.6 5.6a9 9 0 0 1 0 12.8M18.4 5.6a9 9 0 0 0 0 12.8'/>",
    "tennis": "<circle cx='12' cy='12' r='9'/><path d='M5.2 5.6c3.4 3.2 3.4 9.6 0 12.8M18.8 5.6c-3.4 3.2-3.4 9.6 0 12.8'/>",
    "esports": "<rect x='3' y='7' width='18' height='10' rx='5'/><path d='M8 10v4M6 12h4'/><circle cx='15.5' cy='11' r='.6'/><circle cx='17.5' cy='13' r='.6'/>",
    "generic": "<circle cx='12' cy='12' r='9'/><circle cx='12' cy='12' r='4'/>",
}

# (keywords, English label, icon) — most specific first (matched by longest keyword)
_SPORTS = (
    (("futebol americano", "american football"), "American football", "generic"),
    (("ténis de mesa", "tenis de mesa", "table tennis"), "Table tennis", "tennis"),
    (("futebol", "football", "soccer"), "Football", "football"),
    (("basquet", "basket"), "Basketball", "basketball"),
    (("ténis", "tenis", "tennis"), "Tennis", "tennis"),
    (("esports", "e-sports", "cs2", "counter", "dota", "league of legends", "valorant"), "Esports", "esports"),
    (("hóquei", "hoquei", "hockey"), "Ice hockey", "generic"),
    (("andebol", "handball"), "Handball", "generic"),
    (("voleibol", "volleyball", "vólei"), "Volleyball", "generic"),
    (("basebol", "baseball"), "Baseball", "generic"),
    (("rugby",), "Rugby", "generic"),
    (("badminton",), "Badminton", "generic"),
    (("mma", "boxe", "boxing"), "Combat sports", "generic"),
    (("dardos", "darts"), "Darts", "generic"),
    (("snooker", "sinuca"), "Snooker", "generic"),
    (("xadrez", "chess"), "Chess", "generic"),
)


def esc(text: Optional[str]) -> str:
    return escape((text or "").strip(), quote=True)


def sport_info(sport: Optional[str]) -> tuple[str, str]:
    """(English label, icon key). Unknown sports keep their own name with the generic icon."""
    if not sport:
        return "", "generic"
    low = sport.casefold()
    best: tuple[int, str, str] = (0, "", "")
    for keys, label, icon in _SPORTS:
        for k in keys:
            if k in low and len(k) > best[0]:
                best = (len(k), label, icon)
    return (best[1], best[2]) if best[0] else (sport.strip(), "generic")


def icon(name: str) -> str:
    return (
        "<svg viewBox='0 0 24 24' fill='none' stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'>"
        + _ICONS.get(name, _ICONS["generic"])
        + "</svg>"
    )


def wordmark() -> str:
    flame = (
        "<svg viewBox='0 0 24 24'><path fill='#FF8733' d='M12.4 2c.6 3.7 5.1 5.9 5.1 10.6A5.5 5.5 0 0 1 12 18.2"
        "a5.5 5.5 0 0 1-5.5-5.6c0-2.2 1.1-3.6 2.3-4.8.2 1.6 1 2.4 2.1 2.6C10.3 7.3 11 4.6 12.4 2z'/></svg>"
    )
    return f"<div class='mark'>{flame}<span>THEFLAMIA</span></div>"


def header(kind_label: str) -> str:
    return f"<div class='hdr'>{wordmark()}<span class='pill'>{esc(kind_label)}</span></div>"


def footer(risk: str) -> str:
    return f"<div class='ftr'><span class='site'>THEFLAMIA.COM</span><span class='risk'>{esc(risk)}</span></div>"


def kickoff_text(dt: Optional[datetime]) -> str:
    if dt is None:
        return ""
    u = dt.astimezone(timezone.utc)
    return f"{u.day} {_MONTHS[u.month - 1]} · {u:%H:%M} UTC"


def event_html(name: str) -> str:
    """'A vs B' with a muted 'vs'; any other string is shown untouched."""
    parts = re.split(r"\s+(?:vs|–|-)\s+", name.strip(), maxsplit=1)
    if len(parts) == 2 and all(parts):
        return f"{esc(parts[0])}<span class='vs'>vs</span>{esc(parts[1])}"
    return esc(name)


def meta(sport: Optional[str], competition: Optional[str], when: str) -> str:
    label, ico = sport_info(sport)
    bits = [f"{icon(ico)}<span>{esc(label)}</span>" if label else ""]
    if competition:
        bits.append(f"<span>{esc(competition)}</span>")
    if when:
        bits.append(f"<span>{esc(when)}</span>")
    inner = "<span class='sep'></span>".join(b for b in bits if b)
    return f"<div class='meta'>{inner}</div>"


def page(body: str, accent: str) -> str:
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<link rel='stylesheet' href='{T.FONT_URL}'>"
        f"<style>{T.css()}:root{{--accent:{accent}}}</style></head><body>"
        f"<div class='frame'><div class='inner'>{body}</div></div></body></html>"
    )
