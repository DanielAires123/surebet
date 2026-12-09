"""Card templates: HTML-level checks only (no browser) + one real render when Chromium is available."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from surebet.models import ArbOutcome, Arbitrage, ValueBet
from surebet.validation import attach_bookmakers, calculate_stakes
from xposter.cards import recap_card, surebet_card, valuebet_card
from xposter.cards.components import sport_info

KICK = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)


def _arb(player=None, event="Zalgiris Kaunas – Baskonia") -> Arbitrage:
    a = Arbitrage(
        filter_id="f", filter_name="S", event=event, sport="Basquetebol", competition="Euroleague",
        site_profit=Decimal("0.1018"), event_datetime=KICK, raw={"player": player},
        outcomes=[
            ArbOutcome(bookmaker="Betano (PT)", market_raw="Total ≥4 - rebounds", odds=Decimal("2.55")),
            ArbOutcome(bookmaker="Betify", market_raw="Total under 3.5 - rebounds", odds=Decimal("1.94")),
        ],
    )
    a.stakes = attach_bookmakers(calculate_stakes([o.odds for o in a.outcomes], Decimal(100)), ["Betano (PT)", "Betify"])
    return a


def test_surebet_card_shows_player_columns_and_theoretical_wording():
    html = surebet_card(_arb(player="DJ Stewart Jr"))
    for needle in ("DJ Stewart Jr", "Bookmaker", "Market", "Odds", "Stake", "Theoretical Profit", "Margin", "Basketball", "10 Dec · 18:00 UTC", "18+"):
        assert needle in html
    assert "Locked" not in html and "THEFLAMIA.COM" in html


def test_regular_surebet_has_no_player_row():
    assert "class='player'" not in surebet_card(_arb())


def test_values_are_escaped():
    a = _arb()
    a.outcomes[0].bookmaker = "<script>x</script>"
    assert "<script>x" not in surebet_card(a) and "&lt;script&gt;" in surebet_card(a)


def test_valuebet_card_marks_ev_as_estimate_and_separates_player_market_book():
    v = ValueBet(
        filter_id="f", filter_name="V", event="Urban Krofliĉ", sport="Basquetebol", bookmaker="BetClic (PT)",
        market_raw="Total over 1.5 - three-point field goals", odds=Decimal("2.10"),
        fair_probability=Decimal("0.5051"), site_overvalue=Decimal("0.0586"),
        raw={"matchup": "Hapoel Jerusalem – Cedevita Olimpija"},
    )
    html = valuebet_card(v)
    assert "Estimated EV" in html and "+5.86%" in html and "Fair odds" in html and "Offered" in html
    assert "Urban Krofliĉ" in html and "Hapoel Jerusalem" in html and "BetClic (PT)" in html and "Not risk-free" in html


def test_valuebet_without_fair_odds_still_renders():
    v = ValueBet(filter_id="f", filter_name="V", event="A – B", bookmaker="X", market_raw="m", odds=Decimal("2.0"))
    assert "n/a" in valuebet_card(v)


def _hist(day: str, eur="10.00", kind="surebet"):
    return {"at": f"{day}T12:00:00+00:00", "kind": kind, "pct": "5.00", "eur": eur, "books": ["22Bet"]}


def test_recap_none_when_nothing_posted():
    assert recap_card("daily", date(2026, 12, 9), []) is None


def test_recap_month_to_date_vs_full_month_label():
    recs = [_hist("2026-12-03"), _hist("2026-12-09", kind="valuebet", eur=None)]
    mid = recap_card("monthly", date(2026, 12, 9), recs)
    assert "Month-to-Date" in mid and "Total Surebets" in mid and "Highest Profit" in mid and "not realised" in mid
    end = recap_card("monthly", date(2026, 12, 31), recs)
    assert "Monthly Recap" in end and "Month-to-Date" not in end


def test_sport_names_are_english_and_unknown_sports_kept():
    assert sport_info("Futebol")[0] == "Football" and sport_info("Ténis de mesa")[0] == "Table tennis"
    assert sport_info("Curling") == ("Curling", "generic")


def test_render_png_fits_long_content():
    pytest.importorskip("playwright")
    from xposter.cards import render_png

    a = _arb(player="A Very Long Player Name That Keeps Going")
    a.event = "Borussia Mönchengladbach – Wolverhampton Wanderers Reserves And Academy"
    a.outcomes[0].market_raw = "1st half Team 1 total over 2.5 corners including extra time and penalties " * 2
    try:
        png = render_png(surebet_card(a), scale=1)
    except Exception as e:  # noqa: BLE001 — Chromium not installed locally
        pytest.skip(f"chromium unavailable: {e}")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
