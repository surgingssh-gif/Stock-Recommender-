"""
main.py - The daily stock news bot. Run it with:

    python main.py            (normal run: posts to Discord)
    python main.py --dry-run  (prints the message instead of posting it)
    python main.py --force    (runs again even if it already ran today)

Steps:
  1. Get the latest headlines from Finnhub
  2. Ask Claude (one API call) which stocks the news could move, then apply
     the house rules (no repeats, no very jumpy stocks, a fresh #1)
  3. Look up current prices with yfinance
  4. Save every pick to picks_log.csv
  5. Post the message to Discord

If any step fails, the bot keeps going with whatever it has and adds a
note to the message explaining what went wrong.

This is a research tool only. It never places trades.
"""

import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from analyzer import add_price_levels, analyze_headlines, apply_rules, jumpy_limit
from discord_notify import build_message, send_to_discord
from build_dashboard import latest_run_only, read_days, read_picks
from logos import update_logos
from market_data import format_market_data, get_market_backdrop, get_market_movers, get_premarket_moves
from news import fetch_company_news, fetch_headlines
from picks_log import DAYS_DIR, log_picks, save_day_details
from prices import get_daily_swings, get_prices, typical_daily_swing
from track_record import (build_track_record, load_dashboard_data, recent_picks_text, recent_tickers,
                          recently_removed, repeated_top_theme)
from watchlist import FUNDS, RANDOM_UNIVERSE, WATCHLIST

# Company news is fetched for the market-watch companies plus any stock
# picked in the last few days.
RECENT_PICK_DAYS = 5


def followed_companies():
    """Market-watch companies (not funds) plus recent picks, without repeats."""
    picks = read_picks()
    recent_days = sorted({p["date"] for p in picks}, reverse=True)[:RECENT_PICK_DAYS]
    recent = [p["ticker"] for p in picks if p["date"] in recent_days]
    return list(dict.fromkeys([t for t in WATCHLIST if t not in FUNDS] + recent))


# Dates when a "something went wrong" message was already sent, so the
# backup start times don't send the same bad news again (they still retry).
FAILURE_FILE = os.path.join("data", "failure_notes_sent.json")


def failure_note_sent(date_str, path=FAILURE_FILE):
    try:
        with open(path, encoding="utf-8") as f:
            return date_str in json.load(f)
    except (OSError, ValueError):
        return False


def mark_failure_note_sent(date_str, path=FAILURE_FILE):
    try:
        with open(path, encoding="utf-8") as f:
            dates = set(json.load(f))
    except (OSError, ValueError):
        dates = set()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sorted(dates | {date_str})[-60:], f, indent=1)  # the last ~3 months is plenty


def dashboard_url():
    """
    The dashboard's web address. Set DASHBOARD_URL to choose it yourself;
    otherwise, on GitHub Actions it's worked out from the repository name
    (GitHub Pages lives at https://<owner>.github.io/<repo>/).
    """
    url = os.getenv("DASHBOARD_URL")
    if url:
        return url
    repo = os.getenv("GITHUB_REPOSITORY", "")  # e.g. "surgingssh-gif/Stock-Recommender-"
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return None


def main():
    dry_run = "--dry-run" in sys.argv

    # Load API keys from the .env file (on your computer). On GitHub Actions
    # there's no .env file; the keys come from GitHub Secrets instead.
    load_dotenv()
    finnhub_key = os.getenv("FINNHUB_API_KEY")
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL")

    # Use US market time for the date.
    date_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")

    # GitHub starts scheduled runs late (sometimes hours), so the workflow has
    # several start times; whichever runs first does the work and the rest
    # stop here. A manual run (--force) always runs.
    if not dry_run and "--force" not in sys.argv and os.path.exists(os.path.join(DAYS_DIR, f"{date_str}.json")):
        print(f"Already ran for {date_str}, so there's nothing to do. (Use --force to run again.)")
        return

    problems = []  # anything that goes wrong gets noted here

    # --- Step 1: News -------------------------------------------------------
    headlines = []
    if not finnhub_key:
        problems.append("FINNHUB_API_KEY is not set, so no news was fetched.")
    else:
        try:
            headlines = fetch_headlines(finnhub_key)
            print(f"Fetched {len(headlines)} headlines.")
            if not headlines:
                problems.append("Finnhub returned no recent headlines.")
        except Exception as e:
            problems.append(f"News (Finnhub) failed: {e}")

    # --- Step 1b: Company news + what's moving -------------------------------
    # Extras that make the picks better; if they fail, the bot carries on.
    if headlines and finnhub_key:
        try:
            company_news = fetch_company_news(finnhub_key, followed_companies(), skip=headlines)
            headlines += company_news  # added at the end so headline numbers stay in order
            print(f"Fetched {len(company_news)} company headlines.")
        except Exception as e:
            problems.append(f"Company news (Finnhub) failed: {e}")
    market_text = None
    if headlines:
        try:
            market_text = format_market_data(get_market_movers(), get_premarket_moves(list(WATCHLIST)))
        except Exception as e:
            problems.append(f"Market movers (Yahoo) failed: {e}")
        try:
            backdrop = get_market_backdrop()
            if backdrop:
                market_text = "Market backdrop:\n" + backdrop + ("\n\n" + market_text if market_text else "")
        except Exception as e:
            problems.append(f"Market backdrop (Yahoo) failed: {e}")
    # How the bot's recent calls have done (from the dashboard data).
    track_record = build_track_record(load_dashboard_data())
    # What it picked on the last few days, so it doesn't repeat the same bets.
    # Stocks picked on the last few run-days can't be picked again today, and
    # if the #1 idea had the same theme two days running, today's can't.
    # Claude also hears which stocks the rules removed lately (too jumpy, no
    # prices), so it doesn't waste its ideas on them again.
    try:
        days = read_days()
        logged = latest_run_only(read_picks(), days)
        recent = recent_picks_text(logged)
        blocked = recent_tickers(logged, date_str)
        avoid_top_theme = repeated_top_theme(days, date_str)
        removed_lately = recently_removed(days, date_str)
    except Exception:
        recent, blocked, avoid_top_theme, removed_lately = None, [], None, {}

    # Today's jumpiness limit: twice what a typical big company moves in a day
    # (never below 3%). If Yahoo can't say, the plain 3% is used.
    max_swing = jumpy_limit(None)
    if headlines:
        try:
            max_swing = jumpy_limit(typical_daily_swing(RANDOM_UNIVERSE))
        except Exception:
            pass
        print(f"Jumpiness limit today: {max_swing:.1f}% a day.")

    # --- Step 2: Claude analysis --------------------------------------------
    analysis = None
    if headlines:
        if not anthropic_key:
            problems.append("ANTHROPIC_API_KEY is not set, so no analysis was done.")
        else:
            try:
                analysis = analyze_headlines(headlines, anthropic_key, WATCHLIST, track_record, market_text,
                                             recent, blocked, avoid_top_theme, removed_lately, max_swing)
                print(f"Claude suggested {len(analysis['picks'])} picks, {len(analysis.get('top_buys', []))} top ideas "
                      f"and {len(analysis.get('backups', []))} backups.")
            except Exception as e:
                problems.append(f"Analysis (Claude) failed: {e}")

    # --- Step 2b: House rules -----------------------------------------------
    # No repeats, no very jumpy stocks, and a fresh #1 (see
    # analyzer.apply_rules). Needs each idea's usual daily move; if
    # Yahoo can't say, that stock just isn't checked for jumpiness.
    if analysis:
        ideas = analysis["picks"] + analysis.get("top_buys", []) + analysis.get("backups", [])
        try:
            swings = get_daily_swings([i["ticker"] for i in ideas])
        except Exception:
            swings = {}
        analysis = apply_rules(analysis, blocked, swings, avoid_top_theme, max_swing)
        for ticker, why in analysis["dropped"].items():
            print(f"Removed {ticker}: {why}")

    # --- Step 3: Prices -----------------------------------------------------
    prices = {}
    if analysis and analysis["picks"]:
        prices = get_prices([p["ticker"] for p in analysis["picks"]])
        # Turn Claude's target / "proven wrong" percentages into prices.
        add_price_levels(analysis["picks"], prices)
        missing = [t for t, price in prices.items() if price is None]
        if missing:
            problems.append(f"Couldn't get prices for: {', '.join(missing)}")

    # --- Step 4: Log picks --------------------------------------------------
    if analysis and analysis["picks"] and dry_run:
        print("Dry run: picks were NOT saved to picks_log.csv.")
    elif analysis and analysis["picks"]:
        try:
            log_picks(date_str, analysis["picks"], prices)
            save_day_details(date_str, analysis, headlines)
            print("Saved picks to picks_log.csv and data/days/.")
        except Exception as e:
            problems.append(f"Saving picks failed: {e}")

    # --- Step 4b: Company logos for the dashboard (new companies only) -------
    if finnhub_key and not dry_run:
        tickers = list(WATCHLIST) + [p["ticker"] for p in (analysis or {}).get("picks", [])]
        try:
            update_logos(finnhub_key, tickers)
        except Exception as e:
            print(f"Logo lookup failed (the dashboard will use ticker tiles): {e}")

    # --- Step 5: Send the message -------------------------------------------
    # Also print problems here, so they show up in the GitHub Actions log.
    for problem in problems:
        print(f"Problem: {problem}")

    message = build_message(date_str, analysis, prices, problems, headlines, dashboard_url())

    # If today's picks couldn't be made, the backup start times will try
    # again. Only the first try sends the bad news; a later try that works
    # sends the picks as usual. (A manual --force run always sends.)
    finished = bool(analysis and analysis["picks"])
    if not finished and not dry_run and "--force" not in sys.argv and failure_note_sent(date_str):
        print("Today's 'something went wrong' message was already sent, so this try doesn't send another.")
        return

    if dry_run:
        print("\n----- DRY RUN: message not sent -----\n")
        print(message)
        return

    if not webhook_url:
        print("DISCORD_WEBHOOK_URL is not set. Here is the message:\n")
        print(message)
        sys.exit(1)

    try:
        send_to_discord(webhook_url, message)
        print("Message sent to Discord.")
        if not finished:
            mark_failure_note_sent(date_str)
    except Exception as e:
        # Print the message so it's still visible in the logs.
        print(f"Sending to Discord failed: {e}\n")
        print(message)
        sys.exit(1)  # makes the GitHub Actions run show as failed


if __name__ == "__main__":
    main()
