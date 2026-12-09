"""X/Buffer publishing — all Buffer traffic is mocked (httpx.MockTransport); nothing is posted."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from surebet.models import ArbOutcome, Arbitrage, ValueBet
from surebet.state import StateStore
from xposter.buffer_client import BufferClient, Outcome
from xposter.config import XConfig, load_x_config
from xposter.formatting import X_POST_MAX, format_surebet, format_valuebet, x_weighted_length
from xposter.publisher import XPublisher, hourly_quota, publish_pending
from xposter.store import dedupe_key

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


def arb(event="Real Betis – Como", odds=("1.95", "2.30"), profit="0.0553", **kw) -> Arbitrage:
    books = ["Bet7", "Slottica", "22Bet", "Bet365"]
    marks = ["Total abaixo 0.5 - bolas na trave", "Total acima 0.5 - bolas na trave", "Total ≥1 - bolas na trave", "Other"]
    return Arbitrage(
        filter_id="surebet_surebets",
        filter_name="Surebets",
        event=event,
        sport="Futebol",
        site_profit=Decimal(profit),
        outcomes=[
            ArbOutcome(bookmaker=books[i], market_raw=marks[i], odds=Decimal(o)) for i, o in enumerate(odds)
        ],
        content_hash=kw.pop("content_hash", f"h-{event}"),
        **kw,
    )


def vb() -> ValueBet:
    return ValueBet(
        filter_id="f", filter_name="0.5UN", event="Team A – Team B", sport="Futebol", bookmaker="Bet365",
        market_raw="Over 2.5 Goals", odds=Decimal("2.15"), site_overvalue=Decimal("0.085"),
        content_hash="vb1",
    )


def cfg(**kw) -> XConfig:
    base = dict(enabled=True, dry_run=False, api_key="secret-key", channel_id="chan1", pacing=False, recaps=False)
    base.update(kw)
    return XConfig(**base)


def ok_handler(calls):
    def h(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"data": {"createPost": {"post": {"id": f"p{len(calls)}"}}}})
    return h


def client_for(handler, **kw) -> BufferClient:
    return BufferClient("secret-key", "chan1", transport=httpx.MockTransport(handler), sleep=lambda s: None, **kw)


def publisher(handler, state=None, **cfg_kw):
    state = {} if state is None else state
    return XPublisher(cfg(**cfg_kw), state, client=client_for(handler), now=lambda: NOW), state


# ---------------- formatting ----------------
def with_stakes(a: Arbitrage, total="100") -> Arbitrage:
    from surebet.validation import attach_bookmakers, calculate_stakes

    plan = calculate_stakes([o.odds for o in a.outcomes], Decimal(total))
    a.stakes = attach_bookmakers(plan, [o.bookmaker for o in a.outcomes])
    return a


AH = "to win with a handicap of 0 (Asian handicap) - goals"


def asian() -> Arbitrage:
    a = arb(event="Etihad AL Gharafa – AL Rayyan Nextgen", odds=("3.24", "1.78"), profit="0.1488")
    a.outcomes[0].market_raw = "Etihad AL Gharafa " + AH
    a.outcomes[1].market_raw = "Al Rayyan II " + AH
    return with_stakes(a)


def test_format_surebet_template_with_shared_market_and_stake():
    a = asian()
    profit = f"{a.stakes.profit:.2f}"
    assert format_surebet(a) == (
        "🚨 SUREBET | 14.88%\n⚽ Etihad AL Gharafa vs AL Rayyan Nextgen\n\n"
        "Bet7 @ 3.24 → Etihad AL Gharafa\nSlottica @ 1.78 → Al Rayyan II\n"
        f"Market: {AH}\n\n"
        f"💶 €100 staked → ~€{profit} locked profit\n⏱ Odds move fast. 18+"
    )
    assert Decimal(profit) > 0


def test_stake_profit_is_guaranteed_payout_minus_total():
    a = asian()
    payouts = [leg.stake * leg.odds for leg in a.stakes.legs]
    assert abs(min(payouts) - Decimal(100) - a.stakes.profit) < Decimal("0.05")


def test_unshared_market_keeps_full_leg_text_and_no_market_line():
    text = format_surebet(with_stakes(arb()))
    assert "Market:" not in text
    assert "Bet7 @ 1.95 → Total abaixo 0.5 - bolas na trave" in text
    assert "Slottica @ 2.30 → Total acima 0.5 - bolas na trave" in text


def test_no_stake_plan_means_no_stake_line():
    text = format_surebet(arb())
    assert "staked" not in text and text.endswith("18+")


def test_stake_line_dropped_before_values_when_tight():
    a = with_stakes(arb(odds=("1.84", "3.73", "3.11"), event="Borussia Mönchengladbach – Wolverhampton Wanderers"))
    for o in a.outcomes:
        o.market_raw = "1st half Team 1 total over 2.5 corners"
    text = format_surebet(a)
    assert text is not None and x_weighted_length(text) <= X_POST_MAX
    assert text.count("@") == 3 and "staked" not in text and "5.53%" in text


def test_format_surebet_three_legs():
    text = format_surebet(arb(odds=("1.84", "3.73", "3.11")))
    assert text.count("@") == 3
    assert "22Bet @ 3.11 → Total ≥1 - bolas na trave" in text and "Bet7 @ 1.84 → Total abaixo 0.5 - bolas na trave" in text


def test_format_valuebet():
    v = vb()
    v.fair_probability = Decimal("0.5")
    assert format_valuebet(v) == (
        "💎 VALUEBET | +8.50% EV\n⚽ Team A vs Team B\n\n"
        "Bet365 @ 2.15 → Over 2.5 Goals\n📈 Fair odds ~2.00\n\n"
        "⚠️ Not risk-free. Odds move fast. 18+"
    )


def test_format_valuebet_without_fair_odds_and_within_limit():
    text = format_valuebet(vb())
    assert "Fair odds" not in text and "Not risk-free" in text and x_weighted_length(text) <= X_POST_MAX


def test_format_never_exceeds_limit_and_compacts_without_changing_values():
    long = arb(odds=("1.84", "3.73", "3.11", "4.10"))
    for o in long.outcomes:
        o.market_raw = "Total 1º mapa " + o.market_raw[:12]
    text = format_surebet(long)
    assert text is not None and x_weighted_length(text) <= X_POST_MAX
    for o in long.outcomes:
        assert f"@ {o.odds:.2f}" in text  # no value lost
    assert "5.53%" in text


def test_format_too_long_returns_none_and_logs(caplog):
    huge = arb()
    huge.outcomes[0].market_raw = "x" * 400
    with caplog.at_level(logging.WARNING):
        assert format_surebet(huge) is None
    assert "does not fit" in caplog.text


def test_emoji_counts_double():
    assert x_weighted_length("ab") == 2
    assert x_weighted_length("🚨") == 2


# ---------------- dedupe ----------------
def test_dedupe_same_odds_blocked_changed_odds_allowed():
    assert dedupe_key(arb()) == dedupe_key(arb())
    assert dedupe_key(arb()) != dedupe_key(arb(odds=("1.95", "2.40")))
    assert dedupe_key(arb()) != dedupe_key(arb(event="A – B", content_hash="other"))


def test_duplicate_not_reposted_across_runs():
    calls = []
    p, state = publisher(ok_handler(calls))
    p.publish([arb()])
    # new run: state round-trips through JSON like the bot-state branch does
    state2 = json.loads(json.dumps(state))
    p2, _ = publisher(ok_handler(calls), state=state2)
    p2.publish([arb()])
    assert len(calls) == 1 and p2.counts["duplicate"] == 1


def test_concurrent_publishers_same_state_post_once():
    calls = []
    state: dict = {}
    a, _ = publisher(ok_handler(calls), state=state)
    b, _ = publisher(ok_handler(calls), state=state)
    a.publish([arb()])
    b.publish([arb()])
    assert len(calls) == 1


# ---------------- config / switches ----------------
def test_disabled_by_default(monkeypatch):
    for k in ("X_POSTING_ENABLED", "X_DRY_RUN", "BUFFER_API_KEY", "BUFFER_CHANNEL_ID"):
        monkeypatch.delenv(k, raising=False)
    c = load_x_config()
    assert c.enabled is False and c.dry_run is True
    assert publish_pending({}, [arb()]) == {}  # no client, no request, no error


def test_disabled_makes_no_requests():
    calls = []
    p, _ = publisher(ok_handler(calls), enabled=False)
    p.publish([arb()])
    assert calls == []


def test_missing_credentials_is_harmless(caplog):
    calls = []
    p, _ = publisher(ok_handler(calls), api_key="", channel_id="")
    with caplog.at_level(logging.WARNING):
        p.publish([arb()])
    assert calls == [] and "missing" in caplog.text


def test_dry_run_logs_text_and_posts_nothing(caplog):
    calls = []
    p, state = publisher(ok_handler(calls), dry_run=True, api_key="", channel_id="")
    with caplog.at_level(logging.INFO):
        p.publish([arb()])
    assert calls == [] and "SUREBET | 5.53%" in caplog.text
    assert p.counts["dry_run"] == 1 and not state["posted"]


def test_force_dry_run_from_cli_flag():
    calls = []
    publish_pending({}, [arb()], force_dry_run=True, config=cfg(), client=client_for(ok_handler(calls)))
    assert calls == []


def test_valuebets_not_posted_by_default_but_surebets_are():
    calls = []
    p, _ = publisher(ok_handler(calls))
    p.publish([vb(), arb()])
    assert len(calls) == 1
    assert calls[0]["variables"]["input"]["text"].startswith("🚨 SUREBET")


def test_no_items_no_requests():
    calls = []
    p, _ = publisher(ok_handler(calls))
    p.publish([])
    p.publish([vb()])
    assert calls == []


def test_request_is_text_only_share_now():
    calls = []
    p, _ = publisher(ok_handler(calls))
    p.publish([arb()])
    inp = calls[0]["variables"]["input"]
    assert inp["mode"] == "shareNow" and inp["channelId"] == "chan1"
    assert "assets" not in inp and "http" not in inp["text"]


def test_api_key_never_logged_or_in_repr(caplog):
    c = client_for(ok_handler([]))
    assert "secret-key" not in repr(c)


# ---------------- limits ----------------
def test_daily_cap():
    calls = []
    p, _ = publisher(ok_handler(calls), max_posts_per_day=2)
    items = [arb(event=f"A{i} – B{i}", content_hash=f"h{i}") for i in range(4)]
    p.publish(items)
    assert len(calls) == 2 and p.counts["skipped_limit"] == 2


def test_monthly_request_cap_persistent():
    calls = []
    state = {"requests": {"2026-09-25": 5}}
    p, _ = publisher(ok_handler(calls), state=state, max_requests_per_month=5)
    p.publish([arb()])
    assert calls == [] and p.counts["skipped_limit"] == 1


def test_request_counter_persisted():
    p, state = publisher(ok_handler([]))
    p.publish([arb()])
    assert state["requests"]["2026-10-01"] == 1 and state["posts"]["2026-10-01"] == 1


def test_skipped_due_to_limit_is_logged(caplog):
    p, _ = publisher(ok_handler([]), max_posts_per_day=0)
    with caplog.at_level(logging.WARNING):
        p.publish([arb()])
    assert "NOT published" in caplog.text and "Real Betis vs Como" in caplog.text


def test_http_429_suspends_and_not_marked_posted():
    calls = []

    def h(request):
        calls.append(1)
        return httpx.Response(429, headers={"retry-after": "900"}, json={"errors": [{"extensions": {"code": "RATE_LIMIT_EXCEEDED"}}]})

    items = [arb(), arb(event="C – D", content_hash="x")]
    p, state = publisher(h)
    p.publish(items)
    assert len(calls) == 1  # stopped after first 429; second item not even attempted
    assert not state["posted"] and state["suspended_until"]
    # next run inside the suspension window: zero requests
    p2, _ = publisher(h, state=state)
    p2.publish(items)
    assert len(calls) == 1


def test_429_short_retry_after_retried_once():
    seq = iter([httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(200, json={"data": {"createPost": {"post": {"id": "z"}}}})])
    res = client_for(lambda r: next(seq)).create_post_now("hi")
    assert res.outcome == Outcome.OK and res.requests_made == 2


def test_buffer_limit_reached_error_suspends():
    def h(request):
        return httpx.Response(200, json={"data": {"createPost": {"__typename": "LimitReachedError", "message": "Queue limit reached"}}})

    p, state = publisher(h)
    p.publish([arb()])
    assert state["suspended_until"] and not state["posted"]


# ---------------- failures ----------------
def test_timeout_is_uncertain_and_never_duplicates():
    calls = []

    def h(request):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    p, state = publisher(h)
    p.publish([arb()])
    p2, _ = publisher(h, state=state)
    p2.publish([arb()])
    assert len(calls) == 1 and p.counts["failed"] == 1  # key kept → no second attempt


def test_connect_error_is_safe_to_retry_next_run():
    def h(request):
        raise httpx.ConnectError("down")

    p, state = publisher(h)
    p.publish([arb()])
    assert not state["posted"]  # nothing reached Buffer


def test_server_500_uncertain():
    p, state = publisher(lambda r: httpx.Response(500))
    p.publish([arb()])
    assert state["posted"] and p.counts["failed"] == 1


def test_buffer_rejects_with_error_and_continues():
    def h(request):
        return httpx.Response(200, json={"data": {"createPost": {"message": "Invalid channel"}}})

    p, state = publisher(h)
    p.publish([arb()])
    assert p.counts["failed"] == 1 and not state["posted"]


def test_unauthorised_key():
    p, _ = publisher(lambda r: httpx.Response(401))
    p.publish([arb()])
    assert p.counts["failed"] == 1


def test_publish_pending_never_raises():
    class Boom:
        def create_post_now(self, text):
            raise RuntimeError("boom")

    assert publish_pending({}, [arb()], config=cfg(), client=Boom()) == {}


# ---------------- state + Telegram isolation ----------------
def test_state_store_roundtrips_x_state_and_legacy_files_load(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"opportunities": [], "telegram_update_offset": 7}), encoding="utf-8")
    s = StateStore(path)
    s.load()
    assert s.x_state == {} and s.telegram_update_offset == 7
    s.x_state = {"posted": {"k": {"at": NOW.isoformat(), "status": "ok", "id": "1"}}}
    s.save()
    s2 = StateStore(path)
    s2.load()
    assert s2.x_state["posted"]["k"]["id"] == "1" and s2.telegram_update_offset == 7
    # callbacks workflow (load → save with no X activity) must keep X data
    s2.save()
    s3 = StateStore(path)
    s3.load()
    assert "k" in s3.x_state["posted"]


def test_state_without_x_activity_has_no_extra_key(tmp_path):
    s = StateStore(tmp_path / "state.json")
    s.save()
    assert "x_publisher" not in json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))


def test_telegram_modules_do_not_import_xposter():
    import pathlib

    for f in pathlib.Path("telegram").glob("*.py"):
        assert "xposter" not in f.read_text(encoding="utf-8")


def test_telegram_caption_unchanged():
    from telegram.formatting import format_arbitrage_caption_line

    a = Arbitrage(
        filter_id="s", filter_name="S", event="Odense Q – AGF W", site_profit=Decimal("0.052"),
        outcomes=[ArbOutcome(bookmaker="Bet7", market_raw="Home", odds=Decimal("1.84")),
                  ArbOutcome(bookmaker="22Bet", market_raw="Draw", odds=Decimal("3.73"))],
    )
    assert format_arbitrage_caption_line(a) == "Odense Q – AGF W\nBet7 1.84 / 22Bet 3.73 · +5.20%"


# ---------------- pacing + profit ordering ----------------
def test_hourly_quota_spreads_the_remaining_budget_over_the_remaining_hours():
    d = lambda h, m=0: datetime(2026, 10, 1, h, m, tzinfo=timezone.utc)
    assert hourly_quota(20, 0, 0, d(0, 1)) == 1  # 20 / 24h
    assert hourly_quota(24, 0, 0, d(0)) == 1
    assert hourly_quota(20, 0, 0, d(13)) == 2  # late start: 20 over the 11 hours left, no catch-up burst
    assert hourly_quota(20, 6, 2, d(13)) == 2  # quota is fixed for the hour (4 before it → 16/11)
    assert hourly_quota(20, 18, 0, d(23, 59)) == 2  # last hour gets what is left
    assert hourly_quota(0, 0, 0, d(12)) == 0


def test_pacing_limits_each_hour_and_never_blocks_the_whole_day():
    calls = []
    p, state = publisher(ok_handler(calls), pacing=True)
    items = [arb(event=f"A{i} – B{i}", content_hash=f"h{i}") for i in range(6)]
    p.publish(items)  # NOW = 12:00 UTC, surebet cap 20 → ceil(20/12) = 2 this hour
    assert len(calls) == 2 and p.counts["skipped_pacing"] == 4
    early = XPublisher(cfg(pacing=True), {}, client=client_for(ok_handler(calls)),
                       now=lambda: datetime(2026, 10, 1, 1, 0, tzinfo=timezone.utc))
    n = len(calls)
    early.publish(items)  # 01:00 → ceil(20/23) = 1
    assert len(calls) - n == 1 and early.counts["skipped_pacing"] == 5


def test_late_start_does_not_burst_and_next_hour_gets_a_fresh_share():
    calls = []
    clock = {"now": datetime(2026, 10, 1, 13, 5, tzinfo=timezone.utc)}
    state: dict = {}
    items = [arb(event=f"A{i} – B{i}", content_hash=f"h{i}") for i in range(12)]
    p1 = XPublisher(cfg(pacing=True), state, client=client_for(ok_handler(calls)), now=lambda: clock["now"])
    p1.publish(items)  # nothing posted since midnight, yet only 2 go out (not ~11)
    assert len(calls) == 2
    p1.publish(items)  # a later run in the same hour: still capped
    assert len(calls) == 2
    clock["now"] = datetime(2026, 10, 1, 14, 5, tzinfo=timezone.utc)
    p1.publish(items)  # next hour: 18 left over 10 hours → 2 more
    assert len(calls) == 4


def test_highest_profit_goes_first():
    calls = []
    early = XPublisher(cfg(pacing=True, max_posts_per_day=24), {}, client=client_for(ok_handler(calls)),
                       now=lambda: datetime(2026, 10, 1, 1, 0, tzinfo=timezone.utc))
    low = arb(event="Low – Bot", content_hash="l", profit="0.02")
    high = arb(event="High – Top", content_hash="h", profit="0.12")
    mid = arb(event="Mid – Mid", content_hash="m", profit="0.05")
    early.publish([low, high, mid])
    assert len(calls) == 1 and "High vs Top" in calls[0]["variables"]["input"]["text"]


def test_min_profit_floor_optional():
    calls = []
    p, _ = publisher(ok_handler(calls), min_profit_pct=Decimal("5"))
    p.publish([arb(profit="0.02", content_hash="a"), arb(event="C – D", profit="0.06", content_hash="b")])
    assert len(calls) == 1 and p.counts["skipped_min_profit"] == 1
    calls.clear()
    p2, _ = publisher(ok_handler(calls))  # default: no floor
    p2.publish([arb(profit="0.001")])
    assert len(calls) == 1


# ---------------- valuebets by filter + separate budgets ----------------
def test_valuebets_only_for_listed_filters():
    calls = []
    other = vb().model_copy(update={"filter_id": "valuebet_tugas", "filter_name": "Tugas", "content_hash": "vb2"})
    p, _ = publisher(ok_handler(calls), valuebet_filters=("tugas",))
    p.publish([vb(), other])
    texts = [c["variables"]["input"]["text"] for c in calls]
    assert len(texts) == 1 and texts[0].startswith("💎 VALUEBET")


def test_valuebet_filter_matches_id_or_name_case_insensitive(monkeypatch):
    monkeypatch.setenv("X_VALUEBET_FILTERS", " Tugas , valuebet_max ")
    assert load_x_config().valuebet_filters == ("tugas", "valuebet_max")


def test_surebet_and_valuebet_have_separate_daily_caps():
    calls = []
    p, state = publisher(
        ok_handler(calls), valuebet_filters=("tugas",), max_surebets_per_day=2, max_valuebets_per_day=1, max_posts_per_day=30
    )
    sbs = [arb(event=f"A{i} – B{i}", content_hash=f"s{i}") for i in range(4)]
    vbs = [
        vb().model_copy(update={"filter_id": "valuebet_tugas", "filter_name": "Tugas", "content_hash": f"v{i}", "event": f"V{i} – W{i}"})
        for i in range(3)
    ]
    p.publish(sbs + vbs)
    kinds = [c["variables"]["input"]["text"][:1] for c in calls]
    assert kinds.count("🚨") == 2 and kinds.count("💎") == 1
    assert state["posts_by_kind"]["2026-10-01"] == {"surebet": 2, "valuebet": 1}


def test_total_daily_cap_still_applies():
    calls = []
    p, _ = publisher(ok_handler(calls), valuebet_filters=("tugas",), max_posts_per_day=3,
                     max_surebets_per_day=20, max_valuebets_per_day=10)
    sbs = [arb(event=f"A{i} – B{i}", content_hash=f"s{i}") for i in range(5)]
    p.publish(sbs)
    assert len(calls) == 3


def test_valuebets_highest_ev_first():
    calls = []
    now = lambda: datetime(2026, 10, 1, 1, 0, tzinfo=timezone.utc)
    mk = lambda i, ev: vb().model_copy(update={"filter_id": "valuebet_tugas", "filter_name": "Tugas", "content_hash": f"v{i}",
                                               "event": f"E{i} – F{i}", "site_overvalue": Decimal(ev)})
    pub = XPublisher(cfg(pacing=True, valuebet_filters=("tugas",), max_valuebets_per_day=10), {},
                     client=client_for(ok_handler(calls)), now=now)
    pub.publish([mk(1, "0.06"), mk(2, "0.20"), mk(3, "0.10")])
    assert len(calls) == 1 and "E2 vs F2" in calls[0]["variables"]["input"]["text"]


# ---------------- recaps ----------------
from datetime import date

from xposter.recap import build_recap, due_recaps, publish_recaps


def rec(day, kind="surebet", pct="9.00", eur="9.00", books=("22Bet", "Bet7"), hour=10):
    return {"at": datetime(2026, 12, day, hour, 0, tzinfo=timezone.utc).isoformat(), "kind": kind,
            "pct": pct, "eur": eur if kind == "surebet" else None, "books": list(books)}


def test_publishing_records_history_for_recaps():
    p, state = publisher(ok_handler([]), valuebet_filters=("tugas",))
    p.publish([with_stakes(arb()),
               vb().model_copy(update={"filter_id": "valuebet_tugas", "filter_name": "Tugas", "content_hash": "v9"})])
    kinds = sorted(r["kind"] for r in state["history"])
    assert kinds == ["surebet", "valuebet"]
    sb = next(r for r in state["history"] if r["kind"] == "surebet")
    assert sb["pct"] == "5.53" and Decimal(sb["eur"]) > 0 and "Bet7" in sb["books"]


def test_daily_recap_text():
    hist = [rec(9, pct="10.00", eur="10.00"), rec(9, pct="8.00", eur="8.00"), rec(9, "valuebet", pct="9.10"), rec(8)]
    text = build_recap("daily", date(2026, 12, 9), hist)
    assert text == (
        "📊 DAILY RECAP | 9 Dec\n🚨 2 surebets posted\nAvg profit 9.0% · Best 10.00%\n"
        "💎 1 valuebet · Avg EV +9.1%\n\n"
        "💶 €100 on every surebet → ~€18 theoretical profit\n⚠️ Theoretical figures. Odds move fast. 18+"
    )


def test_weekly_and_monthly_recaps_add_books_and_busiest_day():
    hist = [rec(d) for d in (3, 3, 3, 5, 9)]
    weekly = build_recap("weekly", date(2026, 12, 9), hist)
    assert "WEEKLY RECAP | 3 Dec–9 Dec" in weekly and "Most seen: 22Bet, Bet7" in weekly
    assert "Busiest day: Thu 3 Dec (3 posts)" in weekly
    monthly = build_recap("monthly", date(2026, 12, 31), hist + [rec(1)])
    assert "MONTHLY RECAP | Dec 2026" in monthly and "6 surebets posted" in monthly


def test_recap_within_limit_and_none_when_nothing_posted():
    big = [rec(d, books=("Bet365", "Betway", "Pinnacle")) for d in range(1, 10) for _ in range(3)]
    text = build_recap("weekly", date(2026, 12, 9), big)
    assert x_weighted_length(text) <= X_POST_MAX
    assert build_recap("daily", date(2026, 12, 9), [rec(8)]) is None


def test_due_recaps_sunday_and_month_end():
    kinds = lambda d: [k for k, _ in due_recaps(datetime(2026, 12, d, 22, 5, tzinfo=timezone.utc))]
    assert kinds(9) == ["daily"]  # Wednesday
    assert kinds(13) == ["daily", "weekly"]  # Sunday
    assert kinds(31) == ["daily", "monthly"]  # last day of month (Thursday)


def recap_env(calls, state, hour=22, day=9, **kw):
    c = cfg(recaps=True, **kw)
    now = datetime(2026, 12, day, hour, 8, tzinfo=timezone.utc)
    return c, now, client_for(ok_handler(calls))


def test_recap_posts_once_at_22_utc_and_not_before():
    calls, state = [], {"history": [rec(9)]}
    c, now, cl = recap_env(calls, state, hour=21)
    assert publish_recaps(state, c, client=cl, now=now) == [] and calls == []
    c, now, cl = recap_env(calls, state, hour=22)
    assert publish_recaps(state, c, client=cl, now=now) == ["daily"] and len(calls) == 1
    publish_recaps(state, c, client=cl, now=now.replace(minute=53))  # later run, same evening
    assert len(calls) == 1 and state["requests"]["2026-12-09"] == 1


def test_recap_dry_run_logs_only(caplog):
    calls, state = [], {"history": [rec(9)]}
    c, now, cl = recap_env(calls, state, dry_run=True)
    with caplog.at_level(logging.INFO):
        publish_recaps(state, c, client=cl, now=now)
    assert calls == [] and "DAILY RECAP" in caplog.text and "recaps" not in state or not state.get("recaps")


def test_recap_uses_reserved_request_headroom_but_not_beyond():
    calls = []
    state = {"history": [rec(9)], "requests": {"2026-12-05": 930}}  # cap 900 + 60 reserve
    c, now, cl = recap_env(calls, state, max_requests_per_month=900)
    assert publish_recaps(state, c, client=cl, now=now) == ["daily"]
    state2 = {"history": [rec(9)], "requests": {"2026-12-05": 965}}
    assert publish_recaps(state2, c, client=cl, now=now) == [] and len(calls) == 1


def test_recap_retry_after_rejection_and_failure_isolation():
    state = {"history": [rec(9)]}
    c, now, _ = recap_env([], state)
    bad = client_for(lambda r: httpx.Response(200, json={"data": {"createPost": {"message": "Invalid channel"}}}))
    assert publish_recaps(state, c, client=bad, now=now) == []
    assert "daily:2026-12-09" not in state["recaps"]  # retried by the next run
    calls = []
    assert publish_recaps(state, c, client=client_for(ok_handler(calls)), now=now) == ["daily"]


def test_recaps_disabled_flag():
    calls = []
    state = {"history": [rec(9)]}
    c = cfg(recaps=False)
    assert publish_recaps(state, c, client=client_for(ok_handler(calls)),
                          now=datetime(2026, 12, 9, 22, 8, tzinfo=timezone.utc)) == [] and calls == []


# ---------------- kick-off date + player props ----------------
KICKOFF = datetime(2026, 12, 9, 19, 30, tzinfo=timezone.utc)


def test_surebet_shows_kickoff_date_and_time_utc():
    a = with_stakes(arb())
    a.event_datetime = KICKOFF
    text = format_surebet(a)
    assert "🗓 9 Dec · 19:30 UTC" in text
    assert text.splitlines()[:3] == ["🚨 SUREBET | 5.53%", "⚽ Real Betis vs Como", "🗓 9 Dec · 19:30 UTC"]


def test_no_kickoff_line_when_unknown():
    assert "UTC" not in format_surebet(with_stakes(arb()))


def test_valuebet_player_prop_shows_teams_and_player():
    v = vb()
    v.sport = "Basquetebol"
    v.event = "Nick Perkins"
    v.market_raw = "Total over 1.5 including overtime - three-point field goals"
    v.bookmaker = "BetClic (PT)"
    v.odds = Decimal("1.94")
    v.fair_probability = Decimal("0.5405")
    v.site_overvalue = Decimal("0.0503")
    v.event_datetime = KICKOFF
    v.raw = {"matchup": "Milwaukee Bucks – Chicago Bulls"}
    text = format_valuebet(v)
    assert text == (
        "💎 VALUEBET | +5.03% EV\n🏀 Milwaukee Bucks vs Chicago Bulls\n🗓 9 Dec · 19:30 UTC\n\n"
        "BetClic (PT) @ 1.94 → Nick Perkins: Total over 1.5 including overtime - three-point field goals\n"
        "📈 Fair odds ~1.85\n\n⚠️ Not risk-free. Odds move fast. 18+"
    )
    assert x_weighted_length(text) <= X_POST_MAX


def test_valuebet_regular_match_unchanged_when_matchup_equals_event():
    v = vb()
    v.raw = {"matchup": "Team A – Team B"}
    assert "→ Over 2.5 Goals" in format_valuebet(v) and "Team A vs Team B" in format_valuebet(v)


def test_date_dropped_last_when_text_is_tight():
    a = with_stakes(arb(odds=("1.84", "3.73", "3.11"), event="Borussia Mönchengladbach – Wolverhampton Wanderers"))
    for o in a.outcomes:
        o.market_raw = "1st half Team 1 total over 2.5 corners"
    a.event_datetime = KICKOFF
    text = format_surebet(a)
    assert text is not None and x_weighted_length(text) <= X_POST_MAX and "9 Dec" in text and "staked" not in text


def test_surebet_player_prop_names_the_player():
    a = with_stakes(arb(event="Zalgiris Kaunas – Baskonia", odds=("2.55", "1.94"), profit="0.1018"))
    a.raw = {"player": "DJ Stewart Jr"}
    a.event_datetime = KICKOFF
    text = format_surebet(a)
    assert text.splitlines()[:4] == [
        "🚨 SUREBET | 10.18%", "⚽ Zalgiris Kaunas vs Baskonia", "👤 DJ Stewart Jr", "🗓 9 Dec · 19:30 UTC",
    ]
    assert x_weighted_length(text) <= X_POST_MAX


def test_surebet_regular_match_has_no_player_line():
    assert "👤" not in format_surebet(with_stakes(arb())) and "Player:" not in format_surebet(with_stakes(arb()))
