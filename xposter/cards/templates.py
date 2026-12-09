"""Surebet / Valuebet / Recap card templates. Pure presentation: no formulas, only existing values."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional

from surebet.models import Arbitrage, ValueBet
from surebet.percent import format_percent
from xposter.cards import tokens as T
from xposter.cards.components import (
    esc, event_html, footer, header, kickoff_text, meta, page,
)
from xposter.recap import DAYS, MONTHS, summarize

SURE_RISK = (
    "Theoretical figures, not guaranteed results. Odds can change or be withdrawn before every leg is "
    "placed (execution risk). 18+"
)
VALUE_RISK = (
    "Not risk-free. Expected value is a model estimate, not a guarantee. Odds can change quickly. 18+"
)
RECAP_RISK = "Theoretical figures from posted bets, not realised results. Odds move fast. 18+"


def _event_name(name: Optional[str]) -> str:
    return (name or "").replace(" – ", " vs ").replace(" - ", " vs ").strip()


def _money(value: Decimal, places: int = 2, signed: bool = False) -> str:
    q = f"{abs(value):,.{places}f}"
    sign = "+" if signed and value > 0 else "-" if value < 0 else ""
    return f"{sign}€{q}"


# --------------------------------------------------------------------------------------------
# Surebet
# --------------------------------------------------------------------------------------------
def surebet_card(arb: Arbitrage) -> str:
    profit = arb.calculated_profit if arb.calculated_profit is not None else arb.site_profit
    plan = arb.stakes
    player = (arb.raw or {}).get("player")
    stakes = [plan.legs[i].stake if plan and i < len(plan.legs) else None for i in range(len(arb.outcomes))]

    rows = "".join(
        f"<div class='tr'><span class='bk'>{esc(o.bookmaker) or '?'}</span>"
        f"<span class='mk'>{esc(o.market_raw) or 'n/a'}</span>"
        f"<span class='od num r'>{o.odds:.2f}</span>"
        f"<span class='st num r'>{_money(s, 2) if s is not None else '—'}</span></div>"
        for o, s in zip(arb.outcomes, stakes)
    )
    table = (
        "<div class='panel tbl' style='--cols:150px 1fr 88px 112px'>"
        "<div class='tr th'><span class='label'>Bookmaker</span><span class='label'>Market</span>"
        "<span class='label r'>Odds</span><span class='label r'>Stake</span></div>"
        f"{rows}</div>"
    )

    cells = []
    if plan is not None and plan.profit > 0:
        cells.append(
            "<div class='panel cell hero'><div class='label'>Theoretical Profit</div>"
            f"<div class='v num gr'>{_money(plan.profit, 2, signed=True)}</div>"
            f"<div class='s'>on {_money(plan.total, 0 if plan.total == plan.total.to_integral_value() else 2)} total stake</div></div>"
        )
    if profit is not None:
        cells.append(
            "<div class='panel cell"
            + ("" if cells else " hero")
            + f"'><div class='label'>Margin</div><div class='v num gr'>{esc(format_percent(profit))}</div>"
            "<div class='s'>theoretical return</div></div>"
        )
    if plan is not None:
        cells.append(
            "<div class='panel cell'><div class='label'>Legs</div>"
            f"<div class='v num'>{len(arb.outcomes)}</div><div class='s'>all legs must be placed</div></div>"
        )
    cols = {3: "1.5fr 1fr 1fr", 2: "1.4fr 1fr", 1: "1fr"}.get(len(cells), "1fr")
    result = f"<div class='result' style='grid-template-columns:{cols}'>{''.join(cells)}</div>" if cells else ""

    who = (
        f"<div class='player'><i>Player</i> {esc(player)}</div>" if player else ""
    )
    body = (
        header("Surebet")
        + meta(arb.sport, arb.competition, kickoff_text(arb.event_datetime))
        + f"<div class='event'>{event_html(_event_name(arb.event))}</div>"
        + who + table + result + footer(SURE_RISK)
    )
    return page(body, T.GREEN)


# --------------------------------------------------------------------------------------------
# Valuebet
# --------------------------------------------------------------------------------------------
def valuebet_card(vb: ValueBet) -> str:
    event = _event_name(vb.event)
    player = None
    matchup = _event_name((vb.raw or {}).get("matchup"))
    if matchup and matchup.casefold() != event.casefold():  # player prop: site "event" is the player
        player, event = event, matchup
    ev = vb.calculated_ev if vb.calculated_ev is not None else vb.site_overvalue
    fair = None
    if vb.fair_probability is not None and Decimal(0) < vb.fair_probability < Decimal(1):
        fair = Decimal(1) / vb.fair_probability
    offered = vb.odds

    pick = (
        "<div class='panel pick' style='grid-template-columns:200px 1fr'>"
        f"<div><div class='label'>Bookmaker</div><div class='bk' style='margin-top:6px;font-size:24px'>{esc(vb.bookmaker) or '?'}</div></div>"
        f"<div><div class='label'>Market</div><div class='mk' style='font-size:22px;color:var(--fg);font-weight:500;margin-top:6px'>{esc(vb.market_raw)}</div></div>"
        "</div>"
    )

    def bar(label: str, value: Optional[Decimal], top: Decimal, color: str) -> str:
        if value is None:
            return (
                f"<div class='bar'><span class='muted'>{label}</span><span></span>"
                "<span class='num dim' style='text-align:right;font-size:22px'>n/a</span></div>"
            )
        width = float((value - 1) / (top - 1) * 100) if top > 1 else 100.0
        return (
            f"<div class='bar'><span class='muted'>{label}</span>"
            f"<div class='track'><b style='width:{max(width, 4):.1f}%;background:{color}'></b></div>"
            f"<span class='num' style='text-align:right;font-size:26px;font-weight:600;color:{color if color == T.ORANGE else T.TEXT}'>{value:.2f}</span></div>"
        )

    top = max([x for x in (fair, offered) if x is not None] or [Decimal(2)])
    bars = (
        "<div class='panel bars' style='display:flex;flex-direction:column'><div class='label'>Odds comparison</div>"
        + bar("Fair odds", fair, top, T.DIM)
        + bar("Offered", offered, top, T.ORANGE)
        + "<div class='s' style='font-size:12px;color:var(--dim);margin-top:auto;padding-top:12px'>Bars scale from 1.00 · fair odds are an estimate</div></div>"
    )
    ev_cell = (
        "<div class='panel cell hero'><div class='label'>Estimated EV</div>"
        f"<div class='v num or' style='font-size:56px'>{esc(format_percent(ev, signed=True)) if ev is not None else 'n/a'}</div>"
        "<div class='s'>model estimate · not guaranteed</div></div>"
    )
    who = f"<div class='player'><i>Player</i> {esc(player)}</div>" if player else ""
    body = (
        header("Valuebet")
        + meta(vb.sport, vb.competition, kickoff_text(vb.event_datetime))
        + f"<div class='event'>{event_html(event)}</div>"
        + who + pick
        + f"<div class='result' style='grid-template-columns:1.6fr 1fr;flex:1;margin-bottom:24px'>{bars}{ev_cell}</div>"
        + footer(VALUE_RISK)
    )
    return page(body, T.ORANGE)


# --------------------------------------------------------------------------------------------
# Recap
# --------------------------------------------------------------------------------------------
def _nice_step(top: float, ticks: int = 3) -> float:
    raw = top / ticks if top > 0 else 1
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _series(records: list[dict], start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    """Cumulative theoretical surebet profit (EUR) over time, from the published-post history."""
    pts = []
    for r in records:
        if r.get("kind") == "valuebet" or not r.get("eur"):
            continue
        try:
            at = datetime.fromisoformat(r["at"]).astimezone(timezone.utc)
            eur = float(r["eur"])
        except (KeyError, ValueError):
            continue
        if start <= at < end:
            pts.append((at, eur))
    pts.sort()
    total, out = 0.0, []
    for at, eur in pts:
        total += eur
        out.append((at, total))
    return out


def _chart(series: list[tuple[datetime, float]], start: datetime, end: datetime, ticks_x: list[tuple[datetime, str]]) -> str:
    W, H, L, R, Tp, B = 680, 236, 56, 8, 14, 30
    pw, ph = W - L - R, H - Tp - B
    top = max(v for _, v in series)
    step = _nice_step(top)
    ymax = math.ceil(top / step) * step
    span = (end - start).total_seconds() or 1
    X = lambda t: L + (t - start).total_seconds() / span * pw
    Y = lambda v: Tp + ph - v / ymax * ph
    grid, k = "", 0.0
    while k <= ymax + 1e-9:
        lab = f"€{k:,.0f}"
        grid += (
            f"<line x1='{L}' x2='{W - R}' y1='{Y(k):.1f}' y2='{Y(k):.1f}' stroke='{T.BORDER}' stroke-width='1'/>"
            f"<text x='{L - 10}' y='{Y(k) + 4:.1f}' text-anchor='end' fill='{T.DIM}' font-size='12' font-family='Inter,sans-serif'>{lab}</text>"
        )
        k += step
    pts = [(X(start), Y(0))] + [(X(t), Y(v)) for t, v in series]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"{pts[0][0]:.1f},{Y(0):.1f} {line} {pts[-1][0]:.1f},{Y(0):.1f}"
    xl = "".join(
        f"<text x='{X(t):.1f}' y='{H - 8}' text-anchor='{'start' if i == 0 else 'end' if i == len(ticks_x) - 1 else 'middle'}' "
        f"fill='{T.DIM}' font-size='12' font-family='Inter,sans-serif'>{esc(lab)}</text>"
        for i, (t, lab) in enumerate(ticks_x)
    )
    ex, ey = pts[-1]
    return (
        f"<svg viewBox='0 0 {W} {H}' width='100%'><defs><linearGradient id='ga' x1='0' y1='0' x2='0' y2='1'>"
        f"<stop offset='0' stop-color='{T.GREEN}' stop-opacity='.28'/><stop offset='1' stop-color='{T.GREEN}' stop-opacity='0'/></linearGradient></defs>"
        f"{grid}<polygon points='{area}' fill='url(#ga)'/>"
        f"<polyline points='{line}' fill='none' stroke='{T.GREEN}' stroke-width='3' stroke-linejoin='round' stroke-linecap='round'/>"
        f"<circle cx='{ex:.1f}' cy='{ey:.1f}' r='5' fill='{T.BG}' stroke='{T.GREEN}' stroke-width='3'/>{xl}</svg>"
    )


def _dm(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}"


def recap_card(kind: str, today: date, records: list[dict]) -> Optional[str]:
    """Recap card, or None when nothing was posted in the period (same rule as the text recap)."""
    last_of_month = (today + timedelta(days=1)).day == 1
    if kind == "daily":
        start_d, pill, period = today, "Daily Recap", f"{DAYS[today.weekday()]} {_dm(today)} {today.year}"
        ticks = [(0, "00:00"), (12, "12:00"), (24, "24:00")]
    elif kind == "weekly":
        start_d = today - timedelta(days=6)
        pill, period = "Weekly Recap", f"{_dm(start_d)} – {_dm(today)} {today.year}"
        ticks = None
    else:
        start_d = today.replace(day=1)
        if last_of_month:
            pill, period = "Monthly Recap", f"{MONTHS[today.month - 1]} {today.year}"
        else:
            pill, period = "Month-to-Date", f"{_dm(start_d)} – {_dm(today)} {today.year}"
        ticks = None
    s = summarize(records, start_d, today)
    if s["sb_n"] + s["vb_n"] == 0:
        return None

    start = datetime.combine(start_d, time.min, tzinfo=timezone.utc)
    end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=timezone.utc)
    if ticks is not None:
        xt = [(start + timedelta(hours=h), lab) for h, lab in ticks]
    else:
        xt = [(start, _dm(start_d)), (start + (end - start) / 2, _dm((start + (end - start) / 2).date())), (end, _dm(today))]
    series = _series(records, start, end)

    eur = s["sb_eur"]
    if eur is not None and eur > 0:
        hero_lab, hero_val, hero_sub = "Theoretical Profit", _money(Decimal(eur), 0, signed=True), "€100 stake on every surebet posted"
    elif s["sb_avg"] is not None:
        hero_lab, hero_val, hero_sub = "Average Profit", format_percent(s["sb_avg"] / 100), "theoretical, per surebet"
    else:
        hero_lab, hero_val, hero_sub = "Valuebets", str(s["vb_n"]), "posted in the period"
    hero = (
        "<div class='panel cell hero' style='display:flex;flex-direction:column;justify-content:center'>"
        f"<div class='label'>{hero_lab}</div><div class='v num gr' style='font-size:60px;margin-top:8px'>{esc(hero_val)}</div>"
        f"<div class='s' style='font-size:14px;margin-top:8px'>{esc(hero_sub)}</div></div>"
    )
    chart = (
        f"<div class='panel chart'>{_chart(series, start, end, xt)}</div>"
        if series
        else "<div class='panel chart' style='display:flex;align-items:center;justify-content:center;color:var(--dim)'>No stake data for a profit curve</div>"
    )

    def kpi(label: str, value: str, sub: str, cls: str = "") -> str:
        return f"<div class='panel kpi'><div class='label'>{label}</div><div class='v num {cls}'>{esc(value)}</div><div class='s'>{esc(sub)}</div></div>"

    # recap.summarize keeps percent points ("4.20"), the formatter wants fractions
    pp = lambda v: format_percent(Decimal(v) / 100)
    kpis = "".join(
        [
            kpi("Total Surebets", str(s["sb_n"]), "posted", "gr"),
            kpi("Total Valuebets", str(s["vb_n"]), (f"avg est. EV {Decimal(s['vb_avg']) / 100:+.1%}" if s["vb_avg"] is not None else "posted"), "or"),
            kpi("Average Profit", pp(s["sb_avg"]) if s["sb_avg"] is not None else "—", "theoretical, per surebet"),
            kpi("Highest Profit", pp(s["sb_best"]) if s["sb_best"] is not None else "—", "best single surebet"),
        ]
    )
    body = (
        header(pill)
        + f"<div class='meta'><span>{esc(period)}</span></div>"
        + f"<div style='display:grid;grid-template-columns:320px 1fr;gap:16px;margin-top:16px'>{hero}{chart}</div>"
        + f"<div class='kpis'>{kpis}</div>"
        + footer(RECAP_RISK)
    )
    return page(body, T.ORANGE)
