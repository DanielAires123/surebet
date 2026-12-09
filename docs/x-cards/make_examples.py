"""Gera os cartões de exemplo com os modelos reais (Arbitrage / ValueBet / histórico de recap).

Uso:  python docs/x-cards/make_examples.py   ->  docs/x-cards/*.png (2400x1350)
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from surebet.models import ArbOutcome, Arbitrage, ValueBet  # noqa: E402
from surebet.validation import attach_bookmakers, calculate_stakes  # noqa: E402
from xposter.cards import recap_card, render_many, surebet_card, valuebet_card  # noqa: E402

OUT = Path(__file__).parent
KICK = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)


def arb(event, sport, comp, legs, profit, player=None, when=KICK) -> Arbitrage:
    a = Arbitrage(
        filter_id="f", filter_name="Surebets", event=event, sport=sport, competition=comp,
        site_profit=Decimal(profit), event_datetime=when,
        outcomes=[ArbOutcome(bookmaker=b, market_raw=m, odds=Decimal(o)) for b, m, o in legs],
        raw={"player": player},
    )
    a.stakes = attach_bookmakers(calculate_stakes([o.odds for o in a.outcomes], Decimal(100)), [o.bookmaker for o in a.outcomes])
    return a


def history(days: int, today: date) -> list[dict]:
    recs, n = [], 0
    for d in range(days):
        day = today - timedelta(days=days - 1 - d)
        for h in (7, 10, 13, 16, 19, 21):
            n += 1
            recs.append({"at": datetime(day.year, day.month, day.day, h, 20, tzinfo=timezone.utc).isoformat(),
                         "kind": "valuebet" if n % 4 == 0 else "surebet",
                         "pct": f"{2 + (n * 7) % 9 + .3:.2f}", "eur": f"{2 + (n * 7) % 9 + .1:.2f}", "books": ["22Bet", "Bet7"]})
    return recs


def main() -> None:
    sure = arb("Zalgiris Kaunas – Baskonia", "Basquetebol", "Euroleague",
               [("Betano (PT)", "Total ≥4 including overtime - rebounds", "2.55"),
                ("Betify", "Total under 3.5 including overtime - rebounds", "1.94")],
               "0.1018", player="DJ Stewart Jr")
    sure_long = arb("Borussia Mönchengladbach – Wolverhampton Wanderers", "Futebol", "UEFA Europa League",
                    [("Bet7", "1st half Team 1 total over 2.5 corners - including extra time", "2.05"),
                     ("Slottica", "1st half Team 2 total under 2.5 corners - including extra time", "4.10"),
                     ("22Bet", "Asian handicap 0 (draw no bet) - goals, second half only", "4.60")], "0.0526")
    value = ValueBet(filter_id="f", filter_name="Value", event="Urban Krofliĉ", sport="Basquetebol",
                     competition="Euroleague", bookmaker="BetClic (PT)",
                     market_raw="Total over 1.5 including overtime - three-point field goals",
                     odds=Decimal("2.10"), fair_probability=Decimal("0.5051"), site_overvalue=Decimal("0.0586"),
                     event_datetime=KICK, raw={"matchup": "Hapoel Jerusalem – Cedevita Olimpija"})
    today = date(2026, 12, 9)
    cards = {
        "surebet.png": surebet_card(sure), "surebet_3legs_long.png": surebet_card(sure_long),
        "valuebet.png": valuebet_card(value),
        "recap_daily.png": recap_card("daily", today, history(1, today)),
        "recap_weekly.png": recap_card("weekly", today, history(7, today)),
        "recap_month_to_date.png": recap_card("monthly", today, history(9, today)),
    }
    for name, png in render_many(cards).items():
        (OUT / name).write_bytes(png)
        print("ok", name, len(png) // 1024, "KB")


if __name__ == "__main__":
    main()
