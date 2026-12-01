"""
Tests that run WITHOUT any API keys or internet. They swap the real
Finnhub/Claude/yfinance/Discord calls for fake ones.

Run them with:  python -m pytest
"""

import csv
import json
import sys
from pathlib import Path

# Let the tests import main.py, news.py, etc. from the project folder.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import discord_notify
import main
from build_dashboard import build_data, read_picks, score_pick
from discord_notify import DISCLAIMER, DISCORD_LIMIT, _split_message, build_message
from picks_log import log_picks, save_day_details

FAKE_HEADLINES = [
    {"headline": "Oil jumps 5% after supply cut", "summary": "", "source": "Reuters",
     "time": "2026-09-22 11:00 UTC", "published": 1},
]
FAKE_ANALYSIS = {
    "market_mood": "Energy is in focus.",
    "picks": [
        {"ticker": "XOM", "company": "Exxon Mobil", "direction": "bullish",
         "confidence": "medium", "reason": "Higher oil prices lift producer profits."},
        {"ticker": "DAL", "company": "Delta Air Lines", "direction": "bearish",
         "confidence": "low", "reason": "Jet fuel costs rise with oil."},
    ],
}


def test_message_always_ends_with_disclaimer():
    full = build_message("2026-09-22", FAKE_ANALYSIS, {"XOM": 110.5, "DAL": None}, [])
    empty = build_message("2026-09-22", None, {}, ["Everything broke"])
    assert full.endswith(f"_{DISCLAIMER}_")
    assert empty.endswith(f"_{DISCLAIMER}_")
    assert "$110.50" in full and "price n/a" in full


def test_headlines_shown_when_analysis_fails():
    msg = build_message("2026-09-22", None, {}, ["Claude failed"], FAKE_HEADLINES)
    assert "Oil jumps 5%" in msg and "Claude failed" in msg


def test_long_message_is_split_under_discord_limit():
    text = "\n".join(["x" * 150] * 40) + f"\n_{DISCLAIMER}_"
    chunks = _split_message(text)
    assert len(chunks) > 1
    assert all(len(c) <= DISCORD_LIMIT for c in chunks)
    assert chunks[-1].strip().endswith(f"_{DISCLAIMER}_")


def test_log_picks_writes_header_and_rows(tmp_path):
    log_file = tmp_path / "picks_log.csv"
    log_picks("2026-09-22", FAKE_ANALYSIS["picks"], {"XOM": 110.5}, log_file=str(log_file))
    log_picks("2026-09-23", FAKE_ANALYSIS["picks"][:1], {"XOM": 111.0}, log_file=str(log_file))
    rows = list(csv.reader(log_file.open()))
    assert rows[0] == ["date", "ticker", "direction", "reason", "price_at_pick"]
    assert rows[1][:3] == ["2026-09-22", "XOM", "bullish"] and rows[1][4] == "110.5"
    assert rows[2][4] == ""  # DAL had no price
    assert len(rows) == 4


sent_calls = {}  # what the fake Claude was given on the last _run_main


def _run_main(monkeypatch, tmp_path, *, news=None, analysis=None, company_news=()):
    """Runs main() with fake services. Returns the list of messages 'sent'."""
    monkeypatch.chdir(tmp_path)  # so picks_log.csv is written to a temp folder
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    for key in ("FINNHUB_API_KEY", "ANTHROPIC_API_KEY", "DISCORD_WEBHOOK_URL"):
        monkeypatch.setenv(key, "fake")
    monkeypatch.setattr(sys, "argv", ["main.py"])

    def fake_news(_key):
        if isinstance(news, Exception):
            raise news
        return news

    calls = {}

    def fake_analysis(headlines, _key, _watchlist=None, track_record=None, market_data=None, recent_picks=None,
                      blocked=None, avoid_top_theme=None, recently_removed=None, max_swing=3.0):
        calls.update(headlines=headlines, track_record=track_record, market_data=market_data, recent_picks=recent_picks)
        if isinstance(analysis, Exception):
            raise analysis
        return analysis

    sent = []
    sent_calls.clear()
    sent_calls.update(calls=calls)
    # The extra inputs (company news, market movers) are faked too, so no network is used.
    monkeypatch.setattr(main, "fetch_company_news", lambda key, tickers, skip=(): list(company_news))
    monkeypatch.setattr(main, "get_market_movers", lambda: {"Biggest gainers": [("ABC", "ABC Corp", 9.5)]})
    monkeypatch.setattr(main, "get_premarket_moves", lambda tickers: [("NVDA", 1.2)])
    monkeypatch.setattr(main, "update_logos", lambda key, tickers: 0)
    monkeypatch.setattr(main, "get_market_backdrop", lambda: "S&P 500 (SPY): 1 week -1.2%")
    monkeypatch.setattr(main, "fetch_headlines", fake_news)
    monkeypatch.setattr(main, "analyze_headlines", fake_analysis)
    monkeypatch.setattr(main, "get_prices", lambda tickers: {"XOM": 110.5, "DAL": None})
    monkeypatch.setattr(main, "get_daily_swings", lambda tickers: {})
    monkeypatch.setattr(main, "typical_daily_swing", lambda tickers: 1.5)
    monkeypatch.setattr(main, "send_to_discord", lambda url, text: sent.append(text))
    main.main()
    return sent


def test_full_run_logs_and_sends(monkeypatch, tmp_path):
    sent = _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=FAKE_ANALYSIS)
    assert len(sent) == 1 and "XOM" in sent[0]
    assert "Couldn't get prices for: DAL" in sent[0]
    assert (tmp_path / "picks_log.csv").exists()


def test_news_failure_still_sends_message(monkeypatch, tmp_path):
    sent = _run_main(monkeypatch, tmp_path, news=RuntimeError("Finnhub down"))
    assert "News (Finnhub) failed: Finnhub down" in sent[0]
    assert sent[0].endswith(f"_{DISCLAIMER}_")


def test_claude_failure_still_sends_headlines(monkeypatch, tmp_path):
    sent = _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=RuntimeError("overloaded"))
    assert "Analysis (Claude) failed: overloaded" in sent[0]
    assert "Oil jumps 5%" in sent[0]
    assert not (tmp_path / "picks_log.csv").exists()


def test_discord_error_hides_webhook_url(monkeypatch):
    class FakeResponse:
        ok, status_code, text = False, 404, "Unknown Webhook"

    monkeypatch.setattr(discord_notify.requests, "post", lambda *a, **k: FakeResponse())
    try:
        discord_notify.send_to_discord("https://discord.com/api/webhooks/SECRET", "hi")
    except RuntimeError as e:
        assert "SECRET" not in str(e) and "404" in str(e)
    else:
        raise AssertionError("expected an error")


# --- Dashboard ----------------------------------------------------------------


def test_score_pick_flips_bearish_calls():
    bull = score_pick({"direction": "bullish", "price_at_pick": 100.0}, 110.0)
    bear = score_pick({"direction": "bearish", "price_at_pick": 100.0}, 110.0)
    flat = score_pick({"direction": "bearish", "price_at_pick": 100.0}, 100.0)
    none = score_pick({"direction": "bullish", "price_at_pick": None}, 110.0)
    assert bull["return_pct"] == 10.0 and bull["directional_return_pct"] == 10.0 and bull["correct"] is True
    assert bear["directional_return_pct"] == -10.0 and bear["correct"] is False
    assert flat["correct"] is None and str(flat["directional_return_pct"]) == "0.0"  # no "-0.0"
    assert none["correct"] is None and none["return_pct"] is None


def test_read_picks_keeps_latest_duplicate(tmp_path):
    log_file = tmp_path / "picks_log.csv"
    log_picks("2026-09-22", FAKE_ANALYSIS["picks"], {"XOM": 110.5}, log_file=str(log_file))
    log_picks("2026-09-22", FAKE_ANALYSIS["picks"][:1], {"XOM": 112.0}, log_file=str(log_file))
    picks = read_picks(str(log_file))
    assert len(picks) == 2  # XOM counted once
    assert next(p for p in picks if p["ticker"] == "XOM")["price_at_pick"] == 112.0


def test_build_data_scores_and_merges_details(tmp_path):
    picks = [
        {"date": "2026-09-21", "ticker": "XOM", "direction": "bullish", "reason": "r", "price_at_pick": 100.0},
        {"date": "2026-09-21", "ticker": "DAL", "direction": "bearish", "reason": "r", "price_at_pick": 50.0},
        {"date": "2026-09-22", "ticker": "NVDA", "direction": "bullish", "reason": "r", "price_at_pick": 200.0},
    ]
    save_day_details("2026-09-21", FAKE_ANALYSIS, FAKE_HEADLINES, days_dir=str(tmp_path))
    days = {"2026-09-21": json.loads((tmp_path / "2026-09-21.json").read_text())}
    histories = {
        "XOM": [["2026-09-18", 95.0], ["2026-09-21", 100.0], ["2026-09-22", 105.0]],  # up 5%: right
        "DAL": [["2026-09-21", 50.0], ["2026-09-22", 55.0]],                          # up 10%: bearish call wrong
        "NVDA": [["2026-09-22", 200.0]],                                              # flat: too early
    }
    data = build_data(picks, days, histories)

    assert [p["date"] for p in data["picks"]] == ["2026-09-22", "2026-09-21", "2026-09-21"]
    xom = next(p for p in data["picks"] if p["ticker"] == "XOM")
    assert xom["company"] == "Exxon Mobil" and xom["confidence"] == "medium"
    assert xom["history"][0][0] == "2026-09-21"  # history starts at the pick date
    stats = data["stats"]
    assert stats["total_picks"] == 3 and stats["days_tracked"] == 2
    assert stats["judged"] == 2 and stats["correct"] == 1 and stats["hit_rate"] == 50.0
    assert stats["best"]["ticker"] == "XOM" and stats["worst"]["ticker"] == "DAL"
    assert data["charts"]["XOM"][0] == ["2026-09-18", 95.0]  # full history kept for the big chart
    assert data["days"][1]["market_mood"] == "Energy is in focus."
    assert data["days"][1]["headlines"][0]["headline"] == "Oil jumps 5% after supply cut"


def test_picks_get_their_source_article_and_photo(tmp_path):
    headlines = [
        {"headline": "Fed holds rates", "summary": "", "source": "AP", "time": "t1", "url": "https://a/1", "image": ""},
        {"headline": "Oil jumps 5%", "summary": "", "source": "Reuters", "time": "t2", "url": "https://a/2", "image": "https://img/2.jpg"},
    ]
    analysis = {"market_mood": "m", "picks": [
        {"ticker": "XOM", "company": "Exxon", "direction": "bullish", "confidence": "high", "reason": "r", "sources": [1, 2]},
        {"ticker": "DAL", "company": "Delta", "direction": "bearish", "confidence": "low", "reason": "r", "sources": [99]},
    ]}
    save_day_details("2026-09-23", analysis, headlines, days_dir=str(tmp_path))
    days = {"2026-09-23": json.loads((tmp_path / "2026-09-23.json").read_text())}
    picks = [{"date": "2026-09-23", "ticker": t, "direction": "bullish", "reason": "r", "price_at_pick": 10.0} for t in ("XOM", "DAL")]
    data = build_data(picks, days, {})

    xom = next(p for p in data["picks"] if p["ticker"] == "XOM")
    dal = next(p for p in data["picks"] if p["ticker"] == "DAL")
    assert xom["article"]["headline"] == "Oil jumps 5%"  # the source that has a photo wins
    assert xom["article"]["image"] == "https://img/2.jpg"
    assert dal["article"] is None  # a headline number that doesn't exist is ignored
    assert [h["tickers"] for h in data["days"][0]["headlines"]] == [["XOM"], ["XOM"]]
    assert data["days"][0]["headline_count"] == 2


def test_rerun_on_same_day_shows_only_latest_run():
    # Run 1 picked XOM and DAL; run 2 (same day) picked NVDA and XOM.
    picks = [
        {"date": "2026-09-23", "ticker": "XOM", "direction": "bullish", "reason": "r", "price_at_pick": 10.0},
        {"date": "2026-09-23", "ticker": "DAL", "direction": "bearish", "reason": "r", "price_at_pick": 20.0},
        {"date": "2026-09-23", "ticker": "NVDA", "direction": "bullish", "reason": "r", "price_at_pick": 30.0},
        {"date": "2026-09-22", "ticker": "OLD", "direction": "bullish", "reason": "r", "price_at_pick": 5.0},
    ]
    days = {"2026-09-23": {"date": "2026-09-23", "market_mood": "m", "headlines": [], "picks": [
        {"ticker": "NVDA", "company": "NVIDIA"}, {"ticker": "XOM", "company": "Exxon"}]}}
    data = build_data(picks, days, {})
    # DAL is dropped, latest run's order is kept, and days without a detail file are untouched.
    assert [p["ticker"] for p in data["picks"]] == ["NVDA", "XOM", "OLD"]
    assert data["stats"]["total_picks"] == 3


def test_blank_prices_never_become_nan(monkeypatch, tmp_path):
    import math
    import pandas as pd
    import prices
    from build_dashboard import _number

    # Yahoo returning a blank row for today: use the last real price instead.
    class FakeTicker:
        def __init__(self, _t): pass
        def history(self, **_k):
            return pd.DataFrame({"Close": [148.16, float("nan")]})
    monkeypatch.setattr(prices.yf, "Ticker", FakeTicker)
    assert prices.get_price("USO") == 148.16

    # "nan" or blank in the CSV is read as "no price".
    assert _number("nan") is None and _number("") is None and _number("12.5") == 12.5

    # A missing pick price is filled from that day's close.
    picks = [{"date": "2026-09-22", "ticker": "BHF", "direction": "bullish", "reason": "r", "price_at_pick": None}]
    data = build_data(picks, {}, {"BHF": [["2026-09-22", 50.0], ["2026-09-23", 55.0]]})
    p = data["picks"][0]
    assert p["price_at_pick"] == 50.0 and p["return_pct"] == 10.0 and p["correct"] is True
    assert not any(isinstance(v, float) and math.isnan(v) for v in p.values())


def test_picks_are_not_scored_against_older_prices():
    # Yahoo is missing the pick day, so the newest price is from the day before.
    picks = [{"date": "2026-09-22", "ticker": "USO", "direction": "bearish", "reason": "r", "price_at_pick": 144.08}]
    data = build_data(picks, {}, {"USO": [["2026-09-18", 153.82], ["2026-09-21", 148.16]]})
    p = data["picks"][0]
    assert p["price_now"] is None and p["return_pct"] is None and p["correct"] is None


def test_logo_images_are_not_used_as_photos():
    from build_dashboard import _real_photos
    heads = [
        {"headline": "a", "image": "https://static2.finnhub.io/file/finnhub/logo/reuters_logo.jpeg"},
        {"headline": "b", "image": "https://cdn.example/same.png"},
        {"headline": "c", "image": "https://cdn.example/same.png"},
        {"headline": "d", "image": "https://cdn.example/same.png"},
        {"headline": "e", "image": "https://image.cnbcfm.com/real-photo.jpg"},
        {"headline": "f", "image": ""},
    ]
    assert [h["image"] for h in _real_photos(heads)] == ["", "", "", "", "https://image.cnbcfm.com/real-photo.jpg", ""]


def test_watchlist_cards_use_latest_notes():
    from watchlist import WATCHLIST
    days = {
        "2026-09-21": {"date": "2026-09-21", "picks": [], "headlines": [], "watchlist_notes": [{"ticker": "SPY", "note": "old"}]},
        "2026-09-22": {"date": "2026-09-22", "picks": [], "headlines": [], "watchlist_notes": [{"ticker": "SPY", "note": "new"}]},
    }
    cards = build_data([], days, {})["watchlist"]
    assert [c["ticker"] for c in cards] == list(WATCHLIST)
    spy = next(c for c in cards if c["ticker"] == "SPY")
    assert spy["note"] == "new" and spy["note_date"] == "2026-09-22"
    assert next(c for c in cards if c["ticker"] == "AAPL")["note"] is None


def _top_buy(ticker, **extra):
    buy = {"ticker": ticker, "company": ticker + " Inc", "confidence": "medium",
           "pitch": f"{ticker} pitch", "why": "Why.", "risks": "Risks.", "watch": "Watch.", "sources": [1]}
    buy.update(extra)
    return buy


def test_top_buys_become_picks_and_skip_bearish_clashes():
    from analyzer import add_top_buys_to_picks

    result = {
        "market_mood": "",
        "watchlist_notes": [],
        "picks": [dict(p, sources=[1]) for p in FAKE_ANALYSIS["picks"]],
        "top_buys": [_top_buy("XOM"), _top_buy("DAL"), _top_buy("CVX"), _top_buy("CVX"),
                     _top_buy("A"), _top_buy("B"), _top_buy("C"), _top_buy("D")],
    }
    add_top_buys_to_picks(result)
    # DAL was called bearish, so it can't be a top buy; CVX only counts once.
    assert [b["ticker"] for b in result["top_buys"]] == ["XOM", "CVX", "A", "B", "C"]
    # New top buys are added as bullish picks (so they get logged); XOM isn't duplicated.
    tickers = [p["ticker"] for p in result["picks"]]
    assert tickers == ["XOM", "DAL", "CVX", "A", "B", "C"]
    cvx = next(p for p in result["picks"] if p["ticker"] == "CVX")
    assert cvx["direction"] == "bullish" and cvx["reason"] == "CVX pitch"


def test_message_lists_top_buys_first_without_repeats():
    analysis = dict(FAKE_ANALYSIS, top_buys=[_top_buy("XOM", company="Exxon Mobil")])
    msg = build_message("2026-09-22", analysis, {"XOM": 110.5, "DAL": None}, [])
    assert "Top ideas of the day" in msg
    assert "1. ▲ **XOM** (Exxon Mobil) - $110.50 - XOM pitch" in msg
    assert msg.count("**XOM**") == 1  # not repeated under "Other ideas"
    assert "Other ideas" in msg and "**DAL**" in msg
    assert msg.endswith(f"_{DISCLAIMER}_")


def test_dashboard_top_buys_get_prices_from_their_pick():
    picks = [{"date": "2026-09-22", "ticker": "XOM", "direction": "bullish",
              "reason": "r", "price_at_pick": 100.0}]
    days = {"2026-09-22": {"date": "2026-09-22", "market_mood": "", "headlines": FAKE_HEADLINES,
                           "picks": [{"ticker": "XOM", "sources": [1]}],
                           "top_buys": [_top_buy("XOM")]}}
    data = build_data(picks, days, {"XOM": [["2026-09-22", 100.0], ["2026-09-23", 110.0]]})
    (buy,) = data["top_buys"]
    assert buy["rank"] == 1 and buy["why"] == "Why."
    assert buy["price_now"] == 110.0 and buy["return_pct"] == 10.0
    assert buy["article"]["headline"] == FAKE_HEADLINES[0]["headline"]


def test_top_buys_record_compares_top_5_with_other_picks():
    picks = [
        {"date": "2026-09-22", "ticker": t, "direction": d, "reason": "r", "price_at_pick": 100.0}
        for t, d in [("XOM", "bullish"), ("CVX", "bullish"), ("DAL", "bearish")]
    ]
    days = {"2026-09-22": {"date": "2026-09-22", "market_mood": "", "headlines": [],
                           "picks": [{"ticker": t, "sources": []} for t in ("XOM", "CVX", "DAL")],
                           "top_buys": [_top_buy("CVX"), _top_buy("XOM")]}}
    histories = {"XOM": [["2026-09-23", 90.0]], "CVX": [["2026-09-23", 120.0]], "DAL": [["2026-09-23", 95.0]]}
    data = build_data(picks, days, histories)

    ranks = {p["ticker"]: p["top_rank"] for p in data["picks"]}
    assert ranks == {"CVX": 1, "XOM": 2, "DAL": None}
    record = data["stats"]["top_buys"]
    top, rest = record["groups"]
    assert (top["count"], top["hit_rate"], top["avg_directional_return"]) == (2, 50.0, 5.0)
    assert (rest["count"], rest["hit_rate"], rest["avg_directional_return"]) == (1, 100.0, 5.0)
    (day,) = record["by_day"]
    assert [b["ticker"] for b in day["buys"]] == ["CVX", "XOM"]


def test_message_links_to_dashboard_before_disclaimer(monkeypatch):
    monkeypatch.delenv("DASHBOARD_URL", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "Someone/My-Bot")
    url = main.dashboard_url()
    assert url == "https://someone.github.io/My-Bot/"
    msg = build_message("2026-09-22", FAKE_ANALYSIS, {}, [], dashboard_url=url)
    assert url in msg
    assert msg.endswith(f"_{DISCLAIMER}_")


def test_evening_recap_scores_calls_and_ends_with_disclaimer():
    from recap import build_recap, score

    xom = score({"date": "2026-09-25", "ticker": "XOM", "direction": "bullish", "price_at_pick": 100.0}, 102.0)
    dal = score({"date": "2026-09-25", "ticker": "DAL", "direction": "bearish", "price_at_pick": 50.0}, 51.0)
    bhf = score({"date": "2026-09-25", "ticker": "BHF", "direction": "bullish", "price_at_pick": None}, None)
    msg = build_recap("2026-09-25", [xom, dal, bhf], ["XOM"], dashboard="https://x.test/")
    assert "1 of 2 calls worked" in msg
    assert "#1 ✅ ▲ **XOM** +2.00% ($100.00 → $102.00)" in msg
    assert "❌ ▼ **DAL** +2.00%" in msg          # the stock rose, so the bearish call was wrong
    assert "⏳ ▲ **BHF**" in msg
    assert msg.endswith(f"_{DISCLAIMER}_")

    week = [dict(xom, top=True), dict(dal, top=False)]
    friday = build_recap("2026-09-25", [xom, dal], ["XOM"], week)
    assert "Week in review" in friday and "Best call: **XOM** +2.00%" in friday
    assert "Worst call: **DAL** -2.00%" in friday
    assert friday.endswith(f"_{DISCLAIMER}_")


def test_events_calendar_keeps_upcoming_dates_in_order():
    from build_dashboard import build_events

    earnings = {"NVDA": "2026-10-20", "AAPL": "2026-12-30", "XOM": "2026-09-01", "META": None}
    events = build_events(earnings, {"NVDA": "NVIDIA"}, "2026-09-23")
    # Past dates and ones more than 45 days out are left off; the Fed meeting on Oct 28 is in.
    assert [(e["date"], e["label"]) for e in events] == [
        ("2026-10-20", "NVIDIA earnings"),
        ("2026-10-28", "Fed interest-rate decision"),
    ]


def test_sector_moves_and_weekly_report():
    from build_dashboard import sector_moves, weekly_report

    history = [[f"2026-09-{d:02d}", 100.0 + d] for d in range(1, 11)]
    (tech,) = [s for s in sector_moves({"XLK": history}) if s["ticker"] == "XLK"]
    assert tech["changes"]["1D"] == round((110 - 109) / 109 * 100, 2)
    assert tech["changes"]["1M"] is None  # not enough history yet

    def pick(d, t, move, top=None):
        return {"date": d, "ticker": t, "direction": "bullish", "top_rank": top,
                "directional_return_pct": move, "correct": None if move is None else move > 0}

    cards = weekly_report([pick("2026-09-21", "A", 2.0, 1), pick("2026-09-23", "B", -1.0),
                           pick("2026-09-28", "C", None)])
    assert [c["week_start"] for c in cards] == ["2026-09-28", "2026-09-21"]
    last_week = cards[1]
    assert (last_week["count"], last_week["hit_rate"], last_week["top5_hit_rate"]) == (2, 50.0, 100.0)
    assert last_week["best"]["ticker"] == "A" and last_week["worst"]["ticker"] == "B"


def test_pretend_portfolio_follows_the_top_5_and_compares_with_spy():
    from build_dashboard import pretend_portfolio

    picks = [
        {"date": "2026-09-22", "ticker": "A", "top_rank": 1, "price_at_pick": 10.0},
        {"date": "2026-09-22", "ticker": "B", "top_rank": 2, "price_at_pick": 20.0},
        {"date": "2026-09-22", "ticker": "C", "top_rank": None, "price_at_pick": 5.0},  # not a top buy
        {"date": "2026-09-24", "ticker": "C", "top_rank": 1, "price_at_pick": 5.0},
    ]
    histories = {
        "SPY": [["2026-09-21", 100.0], ["2026-09-22", 101.0], ["2026-09-23", 102.0], ["2026-09-24", 103.0]],
        "A": [["2026-09-22", 11.0], ["2026-09-23", 12.0]],   # +10%, then +20%
        "B": [["2026-09-22", 20.0], ["2026-09-23", 18.0]],   # 0%, then -10%
        "C": [["2026-09-24", 5.5]],                          # +10%
    }
    result = pretend_portfolio(picks, histories)
    days = [row[0] for row in result["series"]]
    assert days == ["2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24"]
    top5 = [row[1] for row in result["series"]]
    assert top5 == [10000, 10500.0, 10500.0, 11550.0]  # (+10% + 0%)/2, (+20% - 10%)/2, then all in C +10%
    assert result["series"][-1][2] == 10300.0          # SPY from $100 to $103
    assert (result["top5_return_pct"], result["spy_return_pct"]) == (15.5, 3.0)
    assert pretend_portfolio([], histories) is None


def test_claude_gets_company_news_market_data_and_track_record(monkeypatch, tmp_path):
    company = [{"headline": "Apple unveils new chip", "summary": "", "source": "CNBC",
                "time": "2026-09-22 10:00 UTC", "published": 2, "about": "AAPL"}]
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "data.js").write_text("window.DASHBOARD_DATA = " + json.dumps({"picks": [
        {"date": "2026-09-21", "ticker": "XOM", "direction": "bullish", "confidence": "high",
         "top_rank": 1, "directional_return_pct": 2.5, "correct": True}]}) + ";")
    _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=FAKE_ANALYSIS, company_news=company)
    calls = sent_calls["calls"]
    # Company news is added after the general news, so headline numbers stay in order.
    assert [h["headline"] for h in calls["headlines"]] == [FAKE_HEADLINES[0]["headline"], "Apple unveils new chip"]
    assert "ABC (ABC Corp) +9.50%" in calls["market_data"] and "NVDA +1.20%" in calls["market_data"]
    assert calls["market_data"].startswith("Market backdrop:\nS&P 500 (SPY): 1 week -1.2%")
    assert "Overall: 1 of 1 right (100%)" in calls["track_record"]
    assert "2026-09-21 XOM bullish, high confidence, Top 5 #1: +2.50% (right)" in calls["track_record"]


def test_prompt_marks_company_news():
    from analyzer import _format_headlines

    text = _format_headlines([{"headline": "Apple unveils new chip", "summary": "", "source": "CNBC",
                               "time": "t", "about": "AAPL"}])
    assert text == "1. [t] (CNBC) (about AAPL) Apple unveils new chip"


def test_self_check_shows_in_discord_message():
    msg = build_message("2026-09-22", dict(FAKE_ANALYSIS, self_check="Bearish calls have lagged."), {}, [])
    assert "Self-check:** Bearish calls have lagged." in msg
    assert msg.endswith(f"_{DISCLAIMER}_")


def test_big_move_alerts_fire_once_per_5_percent_step():
    from alerts import build_alert_message, find_alerts, market_is_open

    pick = {"date": "2026-09-22", "ticker": "RCL", "direction": "bullish", "price_at_pick": 100.0, "top_rank": 5}
    quiet = {"date": "2026-09-22", "ticker": "XOM", "direction": "bearish", "price_at_pick": 100.0}

    alerts, state = find_alerts([pick, quiet], {"RCL": 94.0, "XOM": 102.0}, {})
    assert [a["ticker"] for a in alerts] == ["RCL"]          # -6% alerts; +2% doesn't
    assert alerts[0]["working"] is False                      # a bullish call that fell
    assert find_alerts([pick], {"RCL": 93.0}, state)[0] == []  # still in the same 5% step: no repeat
    again, state = find_alerts([pick], {"RCL": 89.0}, state)
    assert len(again) == 1                                     # -11% reaches the next step
    flipped, _ = find_alerts([pick], {"RCL": 106.0}, state)
    assert len(flipped) == 1 and flipped[0]["working"]         # flipped to +6%: alert again

    msg = build_alert_message(alerts, "https://x.test/")
    assert "▲ **RCL** -6.00% since the pick - ❌ against the call" in msg
    assert "Top 5 #5" in msg and msg.endswith(f"_{DISCLAIMER}_")

    from datetime import datetime
    assert market_is_open(datetime(2026, 9, 24, 10, 0))
    assert not market_is_open(datetime(2026, 9, 24, 8, 0))
    assert not market_is_open(datetime(2026, 9, 26, 11, 0))    # Saturday


def test_price_levels_follow_the_direction_of_the_call():
    from analyzer import add_price_levels

    picks = [
        {"ticker": "A", "direction": "bullish", "target_pct": 8, "stop_pct": 5},
        {"ticker": "B", "direction": "bearish", "target_pct": 10, "stop_pct": -4},  # sign ignored
        {"ticker": "C", "direction": "bullish", "target_pct": 200, "stop_pct": 0.1},  # clamped to 1-50%
        {"ticker": "D", "direction": "bullish", "target_pct": 8, "stop_pct": 5},     # no price
    ]
    add_price_levels(picks, {"A": 100.0, "B": 50.0, "C": 10.0, "D": None})
    assert (picks[0]["target_price"], picks[0]["stop_price"]) == (108.0, 95.0)
    assert (picks[1]["target_price"], picks[1]["stop_price"]) == (45.0, 52.0)
    assert (picks[2]["target_price"], picks[2]["stop_price"]) == (15.0, 9.9)
    assert (picks[3]["target_price"], picks[3]["stop_price"]) == (None, None)

    msg = build_message("2026-09-22", {"market_mood": "", "picks": picks[:1] and [dict(picks[0], company="A Inc",
                        confidence="high", reason="r")]}, {"A": 100.0}, [])
    assert "🎯 $108.00 · 🛑 $95.00" in msg and msg.endswith(f"_{DISCLAIMER}_")


def test_hold_periods_and_level_status():
    from build_dashboard import by_horizon, by_theme, horizon_returns, level_status

    history = [["2026-09-21", 99.0]] + [[f"2026-09-{d:02d}", 100.0 + d - 22] for d in range(22, 30)]
    bull = {"date": "2026-09-22", "direction": "bullish", "price_at_pick": 100.0,
            "target_price": 104.0, "stop_price": 95.0}
    h = horizon_returns(bull, history)
    assert h == {"1 day": 0.0, "1 week": 4.0, "1 month": None}   # day 1 = pick day's close
    assert level_status(bull, history) == "target"                 # closed at 104 on the 26th
    bear = dict(bull, direction="bearish", target_price=90.0, stop_price=103.0)
    assert horizon_returns(bear, history)["1 week"] == -4.0
    assert level_status(bear, history) == "stop"

    picks = [dict(bull, theme="AI & tech", horizons=h, correct=True, directional_return_pct=4.0),
             dict(bear, theme="AI & tech", horizons=horizon_returns(bear, history), correct=False, directional_return_pct=-4.0),
             dict(bull, theme="Oil & energy", horizons={"1 day": None, "1 week": None, "1 month": None},
                  correct=None, directional_return_pct=None)]
    themes = by_theme(picks)
    assert [(t["label"], t["count"], t["hit_rate"]) for t in themes] == [("AI & tech", 2, 50.0), ("Oil & energy", 1, None)]
    week = next(r for r in by_horizon(picks) if r["label"] == "1 week")
    assert (week["count"], week["hit_rate"], week["avg_directional_return"]) == (2, 50.0, 0.0)


def test_target_and_stop_alerts_fire_once():
    from alerts import build_alert_message, find_level_alerts

    pick = {"date": "2026-09-22", "ticker": "RCL", "direction": "bullish", "price_at_pick": 100.0,
            "target_price": 108.0, "stop_price": 95.0}
    assert find_level_alerts([pick], {"RCL": 101.0}, {})[0] == []
    alerts, state = find_level_alerts([pick], {"RCL": 94.5}, {})
    assert [a["kind"] for a in alerts] == ["stop"]
    assert find_level_alerts([pick], {"RCL": 94.0}, state)[0] == []  # no repeat
    msg = build_alert_message([], None, alerts)
    assert "🛑 **RCL** reached $95.00, where the bot said the idea is proven wrong" in msg
    assert msg.endswith(f"_{DISCLAIMER}_")
    bear = dict(pick, direction="bearish", target_price=92.0, stop_price=105.0)
    assert [a["kind"] for a in find_level_alerts([bear], {"RCL": 91.0}, {})[0]] == ["target"]


def test_junk_news_is_filtered():
    from news import is_junk

    assert is_junk("Form 8.3 - Gooch & Housego plc - Octopus Investments")
    assert is_junk("PODCAST: Crude hopes - Reuters")
    assert is_junk("Man Group PLC : Form 8.3 - Rotork plc")
    assert is_junk("Christian Dior : le groupe familial Arnault poursuit la simplification de ses structures")
    assert is_junk("Cabot Properties erwirbt modernes Logistikprojekt in der Region Hannover",
                   "HANNOVER, Deutschland - Cabot Properties, ein weltweit tätiger Investor und Betreiber von Logistik")
    assert is_junk("توقيع اتفاقية بين Beam Global وشركة سعودية للطاقة")
    assert not is_junk("Oil jumps 5% after supply cut", "Brent crude rose after OPEC cut output.")
    assert not is_junk("Nestlé and L'Oréal shares rise in Zürich")
    assert not is_junk("Bill de Blasio says the Fed should cut rates", "The former mayor said the la Guardia plan...")


def test_logos_are_looked_up_once_and_saved(monkeypatch, tmp_path):
    import logos

    calls = []

    class FakeResponse:
        def __init__(self, logo):
            self.logo = logo

        def raise_for_status(self):
            pass

        def json(self):
            return {"logo": self.logo}

    def fake_get(url, params, headers, timeout):
        calls.append(params["symbol"])
        assert "token" not in url and headers["X-Finnhub-Token"] == "key"  # key stays out of the URL
        return FakeResponse({"AAPL": "https://img.test/AAPL.png"}.get(params["symbol"], ""))

    monkeypatch.setattr(logos.requests, "get", fake_get)
    path = tmp_path / "logos.json"
    assert logos.update_logos("key", ["AAPL", "SPY"], path) == 2
    assert logos.load_logos(path) == {"AAPL": "https://img.test/AAPL.png", "SPY": ""}
    assert logos.update_logos("key", ["AAPL", "SPY", "AAPL"], path) == 0  # already saved
    assert calls == ["AAPL", "SPY"]


def test_picks_are_scored_from_the_next_open_and_against_the_market():
    from build_dashboard import entry_date

    # Morning run (before 9:30 AM New York time): bought at that day's open.
    assert entry_date("2026-09-24", "2026-09-24T12:31:00Z") == "2026-09-24"
    # Late-night run: bought at the next day's open. Older data without a time: the pick's own day.
    assert entry_date("2026-09-22", "2026-09-23T03:36:36Z") == "2026-09-23"
    assert entry_date("2026-09-22", None) == "2026-09-22"

    picks = [
        {"date": "2026-09-22", "ticker": "UP", "direction": "bullish", "reason": "r", "price_at_pick": 100.0},
        {"date": "2026-09-22", "ticker": "DN", "direction": "bearish", "reason": "r", "price_at_pick": 50.0},
    ]
    days = {"2026-09-22": {"date": "2026-09-22", "picked_at": "2026-09-23T03:36:36Z", "headlines": [],
                           "picks": [{"ticker": "UP", "sources": []}, {"ticker": "DN", "sources": []}],
                           "top_buys": [_top_buy("UP")]}}
    histories = {
        "UP": [["2026-09-22", 100.0], ["2026-09-23", 108.0], ["2026-09-24", 110.0]],
        "DN": [["2026-09-22", 50.0], ["2026-09-23", 49.0], ["2026-09-24", 48.0]],
        "SPY": [["2026-09-22", 500.0], ["2026-09-23", 505.0], ["2026-09-24", 510.0]],
    }
    # UP jumped overnight on the news: it opened at 105, so a real buyer paid 105, not 100.
    opens = {"UP": {"2026-09-22": 99.0, "2026-09-23": 105.0}, "DN": {"2026-09-23": 50.0},
             "SPY": {"2026-09-22": 499.0, "2026-09-23": 500.0}}
    data = build_data(picks, days, histories, opens=opens)
    up = next(p for p in data["picks"] if p["ticker"] == "UP")
    dn = next(p for p in data["picks"] if p["ticker"] == "DN")
    assert (up["entry_date"], up["entry_price"]) == ("2026-09-23", 105.0)
    assert up["return_pct"] == 4.76 and up["market_move_pct"] == 2.0
    assert up["vs_market_pct"] == 2.76 and up["beat_market"] is True
    # Bearish DN fell 4% while the market rose 2%: right, and well ahead of the market.
    assert dn["return_pct"] == -4.0 and dn["vs_market_pct"] == 6.0 and dn["beat_market"] is True
    assert data["stats"]["vs_market"]["rate"] == 100.0
    assert data["stats"]["vs_market"]["top5"]["judged"] == 1
    # The $10k test buys the Top 5 (just UP) and SPY at the same open.
    pf = data["portfolio"]
    assert pf["series"][-1][1:3] == [10476.19, 10200.0]
    assert pf["series"][-1][3] == 10000   # no prices for the random picks in this test, so they stay at $10,000


def test_recap_scores_from_the_open_and_counts_market_beaters():
    from recap import build_recap, open_and_close, score

    sessions = [("2026-09-24", 90.0, 95.0), ("2026-09-25", 100.0, 102.0)]
    assert open_and_close(sessions, "2026-09-25") == (100.0, 102.0)
    assert open_and_close(sessions, "2026-09-28") == (None, None)
    p = score({"date": "2026-09-25", "ticker": "XOM", "direction": "bullish", "price_at_pick": 98.0},
              102.0, entry=100.0, market_move=1.0)
    assert (round(p["move"], 2), round(p["vs_market"], 2)) == (2.0, 1.0)
    msg = build_recap("2026-09-25", [p], [])
    assert "1 of 1 calls worked" in msg and "1 of 1 beat the S&P 500" in msg
    assert "($100.00 → $102.00)" in msg and msg.endswith(f"_{DISCLAIMER}_")


def test_top_ideas_can_be_bearish_and_count_as_bets_against_the_stock():
    from analyzer import add_top_buys_to_picks
    from build_dashboard import pretend_portfolio

    result = {"market_mood": "", "watchlist_notes": [],
              "picks": [dict(p, sources=[1]) for p in FAKE_ANALYSIS["picks"]],  # XOM bullish, DAL bearish
              "top_buys": [_top_buy("DAL", direction="bearish"), _top_buy("XOM", direction="bearish"),
                           _top_buy("TSLA", direction="bearish")]}
    add_top_buys_to_picks(result)
    # DAL matches its bearish pick; XOM clashes with its bullish pick; TSLA is added as a bearish pick.
    assert [b["ticker"] for b in result["top_buys"]] == ["DAL", "TSLA"]
    assert next(p for p in result["picks"] if p["ticker"] == "TSLA")["direction"] == "bearish"

    picks = [{"date": "2026-09-22", "ticker": "A", "direction": "bearish", "top_rank": 1, "price_at_pick": 100.0}]
    histories = {"SPY": [["2026-09-21", 100.0], ["2026-09-22", 100.0]], "A": [["2026-09-22", 90.0]]}
    # The stock fell 10%, so betting against it made 10%.
    assert pretend_portfolio(picks, histories)["series"][-1][1] == 11000.0


def test_recent_picks_are_listed_for_claude():
    from track_record import recent_picks_text

    picks = [{"date": d, "ticker": t, "direction": "bullish"} for d, t in
             [("2026-09-24", "OLD"), ("2026-09-25", "XOM"), ("2026-09-28", "TLT"), ("2026-09-29", "XOM"), ("2026-09-29", "DAL")]]
    assert recent_picks_text(picks) == (
        "2026-09-29: XOM bullish, DAL bullish\n2026-09-28: TLT bullish\n2026-09-25: XOM bullish")
    assert recent_picks_text([]) is None


def test_data_file_stays_small():
    def pick(d, t):
        return {"date": d, "ticker": t, "direction": "bullish", "reason": "r", "price_at_pick": 10.0}

    headline = {"headline": "H", "summary": "long summary", "source": "S", "time": "t", "url": "u", "image": "i"}
    days = {d: {"date": d, "headlines": [headline], "picks": []} for d in ("2026-08-03", "2026-09-28", "2026-09-29")}
    picks = [pick("2026-08-03", "OLD"), pick("2026-09-28", "MID"), pick("2026-09-29", "NEW")]
    histories = {t: [["2026-09-29", 10.0]] for t in ("OLD", "MID", "NEW")}
    data = build_data(picks, days, histories)
    assert set(data["charts"]) == {"MID", "NEW"}   # OLD was picked more than 30 days before the newest pick
    newest, older = data["days"][0], data["days"][1]
    assert newest["headlines"][0]["summary"] == "long summary"   # latest day in full
    assert "summary" not in older["headlines"][0] and older["headlines"][0]["url"] == "u"


def test_later_start_times_skip_once_today_is_done(monkeypatch, tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    (tmp_path / "data" / "days").mkdir(parents=True)
    (tmp_path / "data" / "days" / f"{today}.json").write_text("{}")
    sent = _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=FAKE_ANALYSIS)
    assert sent == [] and not (tmp_path / "picks_log.csv").exists()
    # A manual run (--force) still runs.
    monkeypatch.setattr(sys, "argv", ["main.py", "--force"])
    monkeypatch.setattr(main, "fetch_headlines", lambda key: FAKE_HEADLINES)
    monkeypatch.setattr(main, "analyze_headlines", lambda *a, **k: FAKE_ANALYSIS)
    main.main()
    assert (tmp_path / "picks_log.csv").exists()


def test_recap_remembers_which_days_were_sent(tmp_path):
    from recap import load_sent, mark_sent

    path = tmp_path / "sent.json"
    assert load_sent(path) == set()
    mark_sent("2026-09-29", path)
    mark_sent("2026-09-30", path)
    assert load_sent(path) == {"2026-09-29", "2026-09-30"}


def test_recent_tickers_are_blocked_and_confidence_is_left_alone():
    from analyzer import apply_rules
    from track_record import recent_tickers

    logged = [{"date": d, "ticker": t, "direction": "bullish"} for d, t in
              [("2026-09-28", "OLD"), ("2026-09-29", "VLO"), ("2026-09-30", "TLT"), ("2026-10-01", "DAL"), ("2026-10-02", "TODAY")]]
    # The last 3 run-days before Oct 2 (a forced re-run doesn't block today's own picks).
    assert recent_tickers(logged, "2026-10-02") == ["DAL", "TLT", "VLO"]

    result = {"market_mood": "", "watchlist_notes": [],
              "picks": [dict(p, sources=[1]) for p in FAKE_ANALYSIS["picks"]] + [
                  {"ticker": "VLO", "company": "Valero", "direction": "bullish", "confidence": "medium", "reason": "r", "sources": [1]}],
              "top_buys": [_top_buy("VLO"), _top_buy("XOM", confidence="medium")]}
    result = apply_rules(result, ["VLO", "DAL"])
    assert result["dropped"] == {"DAL": "picked in the last few days", "VLO": "picked in the last few days"}
    assert [p["ticker"] for p in result["picks"]] == ["XOM"]
    # VLO was removed, so XOM is now the #1 idea, and keeps the confidence Claude gave it.
    assert result["top_buys"][0]["ticker"] == "XOM" and result["top_buys"][0]["confidence"] == "medium"


def _idea(ticker, theme, **extra):
    return _top_buy(ticker, theme=theme, direction="bullish", target_pct=5, stop_pct=3, **extra)


def test_house_rules_remove_jumpy_stocks_and_keep_a_fresh_top_idea():
    from analyzer import apply_rules

    energy, deals, tech = "Oil & energy", "Mergers & deals", "AI & tech"
    answer = {
        "market_mood": "m", "watchlist_notes": [],
        "summary": {"big_story": "b", "top_pick": "IONQ, because ...", "watch": "w"},
        "picks": [{"ticker": "OXY", "company": "Occidental", "direction": "bullish", "confidence": "low",
                   "reason": "r", "sources": [1], "theme": energy, "target_pct": 5, "stop_pct": 3}],
        "top_buys": [_idea("IONQ", tech), _idea("VLO", energy), _idea("MPC", energy), _idea("PSX", energy), _idea("KVUE", deals)],
        "backups": [_idea("DINO", energy), _idea("LMT", "Geopolitics"), _idea("ROKU", deals)],
    }
    swings = {"IONQ": 4.1, "VLO": 2.6, "MPC": 2.0, "LMT": 1.2, "ROKU": 2.9, "OXY": 2.2}
    result = apply_rules(answer, swings=swings)

    # IONQ is too jumpy, so the first backup (DINO) fills its place in the Top 5.
    assert [b["ticker"] for b in result["top_buys"]] == ["VLO", "MPC", "PSX", "KVUE", "DINO"]
    assert [p["ticker"] for p in result["picks"]] == ["OXY", "VLO", "MPC", "PSX", "KVUE", "DINO"]
    assert result["dropped"] == {"IONQ": "too jumpy (usually moves 4.1% a day)"}
    # The 60-second summary now names the real #1 idea.
    assert result["summary"]["top_pick"].startswith("VLO Inc (VLO)")
    # Claude's original answer isn't changed.
    assert [b["ticker"] for b in answer["top_buys"]][0] == "IONQ" and "backups" in answer

    # Energy was #1 two days running, so a different theme takes #1 today.
    fresh = apply_rules(answer, swings=swings, avoid_top_theme=energy)
    assert [b["ticker"] for b in fresh["top_buys"]] == ["KVUE", "VLO", "MPC", "PSX", "DINO"]


def test_repeated_top_theme_needs_the_same_theme_two_days_running():
    from track_record import repeated_top_theme

    def day(theme):
        return {"top_buys": [{"ticker": "X", "theme": theme}]}
    days = {"2026-10-19": day("Geopolitics"), "2026-10-20": day("Oil & energy"), "2026-10-21": day("Oil & energy")}
    assert repeated_top_theme(days, "2026-10-22") == "Oil & energy"
    assert repeated_top_theme(days, "2026-10-21") is None          # Geopolitics, then Oil & energy
    assert repeated_top_theme({"2026-10-21": {}}, "2026-10-22") is None


def test_track_record_shows_recent_results_by_theme():
    from track_record import build_track_record

    def call(date, theme, move):
        return {"date": date, "ticker": "X", "direction": "bullish", "theme": theme,
                "directional_return_pct": move, "correct": move > 0}
    old = [call(f"2026-09-{d}", "Oil & energy", 5.0) for d in range(10, 20)]
    new = [call(f"2026-10-{d}", "Oil & energy", -4.0) for d in range(10, 13)]
    text = build_track_record({"picks": new + old})
    assert "By theme: Oil & energy: 10 of 13 right (77%), average +2.92%." in text
    assert "By theme, last 10 run-days: Oil & energy: 7 of 10 right (70%), average +2.30%." in text


def test_daily_swing_is_the_typical_daily_move(monkeypatch):
    import pandas as pd
    import prices

    class FakeTicker:
        def __init__(self, ticker):
            self.ticker = ticker
        def history(self, **_k):
            if self.ticker == "NEW":
                return pd.DataFrame({"Close": [10.0, 11.0]})            # too few prices to tell
            return pd.DataFrame({"Close": [100.0, 103.0] * 12})         # about 3% up or down every day
    monkeypatch.setattr(prices.yf, "Ticker", FakeTicker)
    swings = prices.get_daily_swings(["IONQ", "NEW"])
    assert 2.9 < swings["IONQ"] < 3.1 and swings["NEW"] is None


def test_bought_out_stock_with_missing_prices_uses_the_logged_price():
    # Kenvue was bought on Oct 13 at $17.71. After the buyout closed, Yahoo kept only
    # one day of its prices (Oct 30), which must not count as the day it was bought.
    picks = [{"date": "2026-10-13", "ticker": "KVUE", "direction": "bullish", "reason": "r", "price_at_pick": 17.71}]
    days = {"2026-10-13": {"picked_at": "2026-10-13T17:33:03Z", "picks": [{"ticker": "KVUE", "theme": "Mergers & deals"}],
                           "top_buys": [{"ticker": "KVUE"}]}}
    histories = {"KVUE": [["2026-10-30", 19.31]],
                 "SPY": [["2026-10-14", 100.0], ["2026-10-30", 102.0], ["2026-11-04", 99.0]]}
    opens = {"KVUE": {"2026-10-30": 19.99}, "SPY": {"2026-10-14": 100.0, "2026-10-30": 101.0, "2026-11-04": 100.0}}
    p = build_data(picks, days, histories, opens=opens)["picks"][0]
    assert (p["entry_date"], p["entry_price"]) == ("2026-10-14", 17.71)
    assert p["directional_return_pct"] == 9.03 and p["correct"] is True   # $17.71 -> $19.31
    assert p["market_move_pct"] == 2.0      # the S&P 500 up to KVUE's last price (Oct 30), not Nov 4
    assert p["horizons"] == {"1 day": None, "1 week": None, "1 month": None}


def test_failure_message_is_sent_once_a_day(monkeypatch, tmp_path):
    sent = _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=RuntimeError("invalid x-api-key"))
    assert len(sent) == 1 and "invalid x-api-key" in sent[0]
    # A backup start time tries again but doesn't repeat the bad news...
    assert _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=RuntimeError("invalid x-api-key")) == []
    # ...but still sends the picks if this try works.
    sent = _run_main(monkeypatch, tmp_path, news=FAKE_HEADLINES, analysis=FAKE_ANALYSIS)
    assert len(sent) == 1 and "XOM" in sent[0]


def test_day_details_keep_the_60_second_summary(tmp_path):
    summary = {"big_story": "Oil spikes", "top_pick": "XOM", "watch": "OPEC meeting"}
    save_day_details("2026-10-06", dict(FAKE_ANALYSIS, summary=summary), FAKE_HEADLINES, days_dir=str(tmp_path))
    days = {"2026-10-06": json.loads((tmp_path / "2026-10-06.json").read_text())}
    assert days["2026-10-06"]["summary"] == summary
    data = build_data([], days, {})
    assert data["days"][0]["summary"] == summary   # what the dashboard's "In 60 seconds" box reads


def test_level_status_counts_from_the_entry_day():
    from build_dashboard import level_status

    # Picked mid-day on the 22nd, so it could first be bought on the 23rd. The
    # 22nd's close past the target happened before the pick could be bought.
    history = [["2026-09-22", 105.0], ["2026-09-23", 100.0], ["2026-09-24", 94.0]]
    pick = {"date": "2026-09-22", "entry_date": "2026-09-23", "direction": "bullish",
            "target_price": 104.0, "stop_price": 95.0}
    assert level_status(pick, history) == "stop"


def test_recap_covers_the_picks_bought_at_todays_open():
    from recap import bought_on, build_recap, open_and_close, score

    trading_days = ["2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06"]   # Thu, Fri, Mon, Tue
    days = {
        "2026-10-02": {"picked_at": "2026-10-02T19:13:00Z"},   # Friday 3:13 PM New York time
        "2026-10-05": {"picked_at": "2026-10-05T12:00:00Z"},   # Monday 8:00 AM
        "2026-10-06": {"picked_at": "2026-10-06T17:00:00Z"},   # Tuesday 1:00 PM
    }
    friday = {"date": "2026-10-02", "ticker": "XOM"}
    monday = {"date": "2026-10-05", "ticker": "DAL"}
    tuesday = {"date": "2026-10-06", "ticker": "NVDA"}
    assert bought_on(friday, days, trading_days) == "2026-10-05"    # waits for Monday's open
    assert bought_on(monday, days, trading_days) == "2026-10-05"    # before the open: same day
    assert bought_on(tuesday, days, trading_days) is None           # Wednesday's open hasn't happened
    assert bought_on({"date": "2026-09-01", "ticker": "OLD"}, {}, trading_days) is None   # before our prices

    # Recapping an earlier day uses that day's close, not the latest one.
    sessions = [("2026-10-05", 100.0, 101.0), ("2026-10-06", 101.0, 110.0)]
    assert open_and_close(sessions, "2026-10-05", "2026-10-05") == (100.0, 101.0)

    p = score(dict(friday, direction="bullish", price_at_pick=99.0), 101.0, entry=100.0)
    msg = build_recap("2026-10-05", [p], [])
    assert "Ideas from the 2026-10-02 run, bought at today's open." in msg
    assert msg.endswith(f"_{DISCLAIMER}_")


def test_stocks_without_prices_are_removed_unless_yahoo_is_down():
    from analyzer import apply_rules

    answer = {"market_mood": "m", "watchlist_notes": [], "picks": [],
              "top_buys": [_idea("SPR", "Earnings & guidance"), _idea("XOM", "Oil & energy")],
              "backups": [_idea("WEN", "Consumer & retail"), _idea("KO", "Consumer & retail")]}
    # SPR no longer trades (Yahoo has no prices); WEN is too jumpy; KO fills in.
    result = apply_rules(answer, swings={"SPR": None, "XOM": 1.4, "WEN": 4.1, "KO": 1.0})
    assert [b["ticker"] for b in result["top_buys"]] == ["XOM", "KO"]
    # Removed backups are reported too, so Claude can be told about them tomorrow.
    assert result["dropped"] == {"SPR": "no recent prices, so it may no longer trade",
                                 "WEN": "too jumpy (usually moves 4.1% a day)"}
    # If Yahoo has no prices for most stocks, Yahoo is the problem: nothing is removed.
    outage = apply_rules(answer, swings={"SPR": None, "XOM": None, "WEN": None, "KO": 1.0})
    assert [b["ticker"] for b in outage["top_buys"]] == ["SPR", "XOM", "WEN", "KO"] and outage["dropped"] == {}


def test_claude_hears_what_the_rules_removed_lately(monkeypatch, tmp_path):
    import analyzer
    from track_record import recently_removed

    days = {
        "2026-11-05": {"dropped": {"LUV": "too jumpy (usually moves 3.0% a day)", "OLD": "too jumpy (usually moves 5.0% a day)"}},
        "2026-11-06": {"dropped": {"LUV": "too jumpy (usually moves 3.1% a day)", "XOM": "picked in the last few days"}},
        "2026-11-09": {"dropped": {"SPR": "no recent prices, so it may no longer trade"}},
        "2026-11-10": {},
        "2026-11-11": {"dropped": {"TODAY": "too jumpy (usually moves 9.0% a day)"}},
    }
    # The last 3 run-days before Nov 11: repeats are left out (they're blocked anyway), the newest reason wins.
    removed = recently_removed(days, "2026-11-11")
    assert removed == {"LUV": "too jumpy (usually moves 3.1% a day)", "SPR": "no recent prices, so it may no longer trade"}

    # And it's in what Claude is sent, along with the "fresh #1" rule.
    sent = {}

    class FakeClient:
        def __init__(self, api_key):
            self.beta = self
            self.messages = self
        def create(self, **kwargs):
            sent.update(kwargs)
            reply = {"market_mood": "m", "picks": [], "watchlist_notes": [], "top_buys": [], "backups": [],
                     "self_check": "s", "summary": {"big_story": "b", "top_pick": "t", "watch": "w"}}
            block = type("Block", (), {"type": "text", "text": json.dumps(reply)})
            return type("Response", (), {"stop_reason": "end_turn", "content": [block]})
    monkeypatch.setattr(analyzer.anthropic, "Anthropic", FakeClient)
    analyzer.analyze_headlines(FAKE_HEADLINES, "key", avoid_top_theme="Oil & energy", recently_removed=removed, max_swing=4.0)
    message = sent["messages"][0]["content"]
    assert "Today's jumpiness limit: 4.0% a day." in message
    assert "Recently removed by the rules (don't suggest these): LUV (too jumpy (usually moves 3.1% a day)), SPR (" in message
    assert 'Your #1 idea was a "Oil & energy" idea on each of the last two days' in message


def test_day_details_keep_what_the_rules_removed(tmp_path):
    analysis = dict(FAKE_ANALYSIS, dropped={"WEN": "too jumpy (usually moves 4.1% a day)"})
    save_day_details("2026-11-11", analysis, FAKE_HEADLINES, days_dir=str(tmp_path))
    saved = json.loads((tmp_path / "2026-11-11.json").read_text())
    assert saved["dropped"] == {"WEN": "too jumpy (usually moves 4.1% a day)"}


def test_chance_of_luck_is_a_coin_flip_calculation():
    from build_dashboard import chance_of_luck, skill_or_luck

    assert chance_of_luck(1, 1) == 50.0
    assert chance_of_luck(11, 22) == 58.4      # half the days: easily luck
    assert chance_of_luck(15, 20) == 2.1       # 15 of 20 days: hard to explain by luck
    assert chance_of_luck(0, 0) is None
    # Each day counts once: two calls on the 22nd average +1%, one on the 23rd is -2%.
    calls = [{"date": "2026-09-22", "vs_market_pct": 3.0}, {"date": "2026-09-22", "vs_market_pct": -1.0},
             {"date": "2026-09-23", "vs_market_pct": -2.0}, {"date": "2026-09-24", "vs_market_pct": None}]
    assert skill_or_luck(calls) == {"days": 2, "days_beat": 1, "chance_pct": 75.0, "days_needed": None}
    week = [{"date": f"2026-10-{d:02d}", "vs_market_pct": 1.0} for d in range(1, 23)]
    assert skill_or_luck(week)["days_needed"] == 16   # 16 of 22 winning days: under a 5% chance by luck


def test_random_picks_copy_the_days_mix_and_never_change():
    from build_dashboard import random_picks
    from watchlist import RANDOM_UNIVERSE

    days = {"2026-11-12": {"picks": [{"ticker": "IBM"}, {"ticker": "NOC"}],
                           "top_buys": [{"ticker": "IBM", "direction": "bullish"}, {"ticker": "NOC", "direction": "bearish"},
                                        {"ticker": "CL", "direction": "bullish"}]},
            "2026-11-13": {"picks": [], "top_buys": []}}
    drawn = random_picks(days)
    assert [(p["date"], p["direction"], p["top_rank"]) for p in drawn] == [
        ("2026-11-12", "bullish", 1), ("2026-11-12", "bearish", 2), ("2026-11-12", "bullish", 3)]
    tickers = [p["ticker"] for p in drawn]
    assert len(set(tickers)) == 3 and all(t in RANDOM_UNIVERSE and t != "IBM" for t in tickers)  # never the bot's own picks
    assert random_picks(days) == drawn   # same day, same draw, every rebuild


def test_bot_is_compared_with_the_random_picks(monkeypatch):
    import build_dashboard

    monkeypatch.setattr(build_dashboard, "RANDOM_UNIVERSE", ["RND"])
    picks = [{"date": "2026-11-12", "ticker": "BOT", "direction": "bullish", "reason": "r", "price_at_pick": 100.0}]
    days = {"2026-11-12": {"picked_at": "2026-11-12T13:00:00Z", "picks": [{"ticker": "BOT"}],
                           "top_buys": [{"ticker": "BOT", "direction": "bullish"}]}}
    histories = {"BOT": [["2026-11-12", 104.0], ["2026-11-13", 106.0]],
                 "RND": [["2026-11-12", 50.0], ["2026-11-13", 51.0]],
                 "SPY": [["2026-11-12", 100.0], ["2026-11-13", 101.0]]}
    opens = {"BOT": {"2026-11-12": 100.0}, "RND": {"2026-11-12": 50.0}, "SPY": {"2026-11-12": 100.0}}
    data = build_data(picks, days, histories, opens=opens)

    rnd = data["random"]
    assert rnd["bot"]["avg_move"] == 6.0 and rnd["random"]["avg_move"] == 2.0   # BOT +6%, the random stock +2%
    assert (rnd["days"], rnd["days_bot_ahead"], rnd["chance_pct"]) == (1, 1, 50.0)
    assert rnd["beats_draws_pct"] == 100.0   # the only possible random draw (+2%) is below the bot (+6%)
    assert rnd["latest"] == {"date": "2026-11-12", "picks": [{"ticker": "RND", "direction": "bullish"}]}
    # The $10,000 test carries the random Top 5 as its 4th number: $10,000 -> $10,200.
    assert data["portfolio"]["series"][-1] == ["2026-11-13", 10600.0, 10100.0, 10200.0]
    assert data["portfolio"]["random_return_pct"] == 2.0
    assert data["stats"]["luck"] == {"days": 1, "days_beat": 1, "chance_pct": 50.0, "days_needed": None}


def test_bot_is_ranked_against_many_random_draws(monkeypatch):
    import build_dashboard

    # Four stocks to draw from: two rose 10%, two fell 10%. Bullish Top 5 of 2 stocks a day.
    monkeypatch.setattr(build_dashboard, "RANDOM_UNIVERSE", ["U1", "U2", "D1", "D2"])
    days = {"2026-11-12": {"picked_at": "2026-11-12T13:00:00Z", "picks": [],
                           "top_buys": [{"ticker": "B1", "direction": "bullish"}, {"ticker": "B2", "direction": "bullish"}]}}
    histories = {t: [["2026-11-12", 100.0], ["2026-11-13", 110.0 if t[0] == "U" else 90.0]] for t in ["U1", "U2", "D1", "D2"]}
    opens = {t: {"2026-11-12": 100.0} for t in histories}

    def bot(move):
        return [{"date": "2026-11-12", "ticker": t, "direction": "bullish", "top_rank": i + 1,
                 "directional_return_pct": move} for i, t in enumerate(["B1", "B2"])]
    # Random pairs average +10% (1 in 6), 0% (4 in 6) or -10% (1 in 6).
    assert build_dashboard.beats_random_draws(bot(20.0), days, histories, opens) == 100.0
    assert build_dashboard.beats_random_draws(bot(-20.0), days, histories, opens) == 0.0
    middle = build_dashboard.beats_random_draws(bot(5.0), days, histories, opens)   # beats the 0% and -10% draws
    assert 78 < middle < 89
    assert build_dashboard.beats_random_draws([], days, histories, opens) is None


def test_recap_after_midnight_still_covers_the_last_trading_day():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from recap import day_to_recap

    ny = ZoneInfo("America/New_York")
    trading_days = ["2026-11-20", "2026-11-23", "2026-11-24"]   # Fri, Mon, Tue (prices so far)
    # GitHub started Monday's recap at 12:17 AM Tuesday: it's still Monday's recap.
    assert day_to_recap(trading_days[:2], datetime(2026, 11, 24, 0, 17, tzinfo=ny)) == "2026-11-23"
    # During the trading day, today's close isn't in yet, so it's the day before.
    assert day_to_recap(trading_days, datetime(2026, 11, 24, 15, 0, tzinfo=ny)) == "2026-11-23"
    assert day_to_recap(trading_days, datetime(2026, 11, 24, 17, 5, tzinfo=ny)) == "2026-11-24"
    # A Saturday morning run recaps Friday.
    assert day_to_recap(trading_days[:1], datetime(2026, 11, 21, 6, 0, tzinfo=ny)) == "2026-11-20"
    assert day_to_recap([], datetime(2026, 11, 24, 17, 5, tzinfo=ny)) is None


def test_jumpiness_limit_follows_the_market(monkeypatch):
    from analyzer import apply_rules, jumpy_limit
    import prices

    assert jumpy_limit(1.5) == 3.0     # calm market (October 2026): twice a typical big company = 3%
    assert jumpy_limit(1.99) == 4.0    # a swinging market (late November): the limit rises with it
    assert jumpy_limit(0.9) == 3.0     # never below 3%
    assert jumpy_limit(None) == 3.0    # Yahoo couldn't say: the plain 3%

    answer = {"market_mood": "m", "watchlist_notes": [], "picks": [],
              "top_buys": [_idea("BBY", "Consumer & retail"), _idea("MRVL", "AI & tech")], "backups": []}
    swings = {"BBY": 3.2, "MRVL": 8.9}
    assert [b["ticker"] for b in apply_rules(answer, swings=swings)["top_buys"]] == []          # 3% limit: both out
    assert [b["ticker"] for b in apply_rules(answer, swings=swings, max_swing=4.0)["top_buys"]] == ["BBY"]

    # A typical big company's swing is the middle value of the group.
    group = dict(zip([f"T{i}" for i in range(12)], [1.0, 2.0, 3.0, None] + [1.5] * 8))
    monkeypatch.setattr(prices, "get_daily_swings", lambda tickers: group)
    assert prices.typical_daily_swing(list(group)) == 1.5
    monkeypatch.setattr(prices, "get_daily_swings", lambda tickers: {"A": 1.0, "B": None})
    assert prices.typical_daily_swing(["A", "B"]) is None    # too few to tell
