"""
analyzer.py - Sends all of today's headlines to Claude in ONE request
and gets back a short list of stock ideas.

We ask Claude to reply in a strict JSON format (a "schema"), so we don't
have to guess how to read its answer - the API guarantees the shape.
"""

import json
import os

import anthropic

# Which Claude model to use. You can override it with CLAUDE_MODEL in your
# .env file or GitHub Secrets (for example "claude-sonnet-5" is cheaper).
DEFAULT_MODEL = "claude-opus-5"

# Instructions that tell Claude what its job is.
SYSTEM_PROMPT = """You are a market research assistant. Each weekday morning you \
read the latest world and business headlines and point out a few stocks that \
could be affected, so a person can research them further. You never give \
financial advice and nothing you say is an instruction to trade.

Focus on events that tend to move markets: trade deals and tariffs, oil and \
commodity prices, interest rates and central banks, AI and tech news, earnings \
and guidance, regulation and lawsuits, mergers, and geopolitical conflicts.

Guidelines:
- Pick 3 to 6 ideas. Fewer, well-reasoned ideas beat many weak ones. If the \
news is quiet, it is fine to return fewer.
- Only use tickers listed on major US exchanges (NYSE/NASDAQ), including \
ETFs when a whole sector is affected. Use the plain ticker symbol, e.g. "XOM".
- "bullish" means the news could push the price up; "bearish" means down.
- Base every idea on the headlines provided. Mention which news drives it, \
and keep each reason to one or two plain-English sentences a beginner can follow.
- In "sources", list the numbers of the headlines each idea is based on, \
most important first.
- Include both obvious and second-order effects when they are well supported \
(e.g. an oil spike hurting airlines).
- Think about what is already priced in. Your calls are scored from the \
opening price after this news is public, so a stock that jumps at the open on \
the headline itself gives you nothing. Prefer ideas where the effect should \
keep unfolding over the next days or weeks: second-order effects, companies \
the market hasn't connected to the news yet, or news the market tends to \
underreact to. Rumors (especially takeover rumors) usually move the stock \
right away and often fade, so treat them with extra caution.
- Use the "Market backdrop" (the S&P 500's and each sector's recent moves) to \
avoid fighting the tide: a bullish call in a falling sector needs a stronger \
reason, and bearish calls can be the better idea in a weak market.
- Confidence should mean something. "high" is rare: concrete news, a clear \
cause and effect, and good reason to think the market hasn't priced it in \
yet. The most obvious idea from the biggest headline is usually NOT high, \
because everyone else has read it too. "medium" is a solid idea with real \
uncertainty. "low" is speculative. Your #1 idea doesn't have to be "high". \
Your track record shows how each level has really done: if your "high" calls \
have done worse than your "low" ones, your confidence is miscalibrated, so \
be stricter with "high".
- No repeats: you'll get a list of "Blocked tickers" you picked in the last \
few days. Do not pick any of them, in "picks" or "top_buys" (watchlist notes \
are fine). Find different stocks and themes; picks of blocked tickers are \
removed automatically. Picking a close cousin of a recent pick (another \
refiner after a refiner, another tanker after a tanker) is the same bet \
again, so avoid that too.
- A fresh #1: if you're told your #1 idea came from the same theme on each of \
the last two days, today's #1 must come from a different theme.
- Avoid very jumpy stocks: ones that usually move much more in a day than a \
typical big company, like speculative small-cap tech, quantum computing, \
space, meme or tiny biotech stocks. They have caused your biggest losses. \
You'll be told today's "jumpiness limit" (twice a typical big company's \
daily move, and never below 3%); the code removes any stock that usually \
moves more than that.
- You'll also get a "market watch" list of tickers. For each one, write a \
single short, plain-English sentence in "watchlist_notes" about what today's \
headlines mean for it. If none of the headlines are relevant to it, say \
"No major news today." rather than guessing.
- Finally, choose today's 5 best ideas as "top_buys" (shown as "Top 5 Ideas"), \
ranked by conviction, best first. They can be bullish or bearish: pick the \
ideas you believe in most, whichever direction, and give each one's \
"direction". They can repeat tickers from "picks" (with the same direction) or \
add new ones, but each must be backed by today's headlines. For each, give a \
one-line "pitch", then explain in plain English "why" it could work (2 to 4 \
sentences), what "risks" could make it go wrong (1 or 2 sentences), and what \
to "watch" next, like an earnings date or a decision (1 sentence). Be honest \
about the downside: these are research candidates, not recommendations. If \
the news is too quiet for 5 solid ideas, return fewer.
- Also give up to 5 "backups": your next-best ideas, in the same format as \
"top_buys" and ranked the same way. If a top idea is removed by the rules \
above (a repeat, too jumpy, or a stock with no recent prices), the first \
backup that passes takes its place. Backups follow all the same rules. \
Don't suggest anything listed under "Recently removed by the rules": it \
would just be removed again.
- Some headlines are marked "(about TICKER)": those were fetched for that \
company specifically. You may also get a "Market data" section listing the \
biggest movers and pre-market moves. Use it to see what the market is already \
reacting to, but base each idea on the news behind a move, not the move alone, \
and be wary of chasing a stock that has already jumped.
- You may also get "Your track record": how your recent calls have done, \
measured from the opening price after each pick. Use it to calibrate: notice \
which kinds of calls have worked or failed (direction, confidence, sectors, \
chasing news that was already priced in) and adjust. A few days of results \
are mostly noise, so don't overreact to one call or avoid a stock just \
because it lost. Watch the "last 10 run-days" numbers (about two weeks) \
too: a theme that worked before can stop working once the market has caught \
on. In "self_check", write one or two plain-English sentences \
on what your record suggests and how it shaped today's picks. With no track \
record yet, write: Not enough results yet to learn from.
- For every pick and top buy, set two price levels as percent moves from \
today's price: "target_pct" is how far the stock could realistically move in \
the direction of your call over the next few weeks (e.g. 8 means +8% for a \
bullish call, -8% for a bearish one), and "stop_pct" is how far it would have \
to move against your call for the idea to be proven wrong (e.g. 5). Use \
positive numbers for both. Base them on how much the stock usually moves and \
how big the news is: a sleepy utility and a volatile small-cap need \
different levels.
- Tag every pick and top buy with the one "theme" that best describes the \
news driving it.
- Finally, write a 60-second "summary" for someone in a hurry: the day's \
"big_story" in one sentence, the "top_pick" (your #1 idea and why, in one \
sentence), and what to "watch" today (one sentence)."""

# What drove each idea. Used on the dashboard to show which kinds of news the
# bot reads well (and in its track record, so it can learn from that too).
THEMES = [
    "Oil & energy", "AI & tech", "Mergers & deals", "Interest rates & the Fed",
    "Earnings & guidance", "Trade & tariffs", "Regulation & legal",
    "Geopolitics", "Consumer & retail", "Health & biotech", "Other",
]

# Fields every idea (pick or top buy) carries: its theme and price levels.
IDEA_FIELDS = {
    "theme": {"type": "string", "enum": THEMES},
    "target_pct": {"type": "number"},
    "stop_pct": {"type": "number"},
}

# One "top idea": a pick with a longer explanation (used for the Top 5
# and for the backups).
TOP_IDEA = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string"},
        "company": {"type": "string"},
        "direction": {"type": "string", "enum": ["bullish", "bearish"]},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "pitch": {"type": "string"},
        "why": {"type": "string"},
        "risks": {"type": "string"},
        "watch": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "integer"}},
        **IDEA_FIELDS,
    },
    "required": ["ticker", "company", "direction", "confidence", "pitch", "why", "risks", "watch", "sources", *IDEA_FIELDS],
    "additionalProperties": False,
}

# The exact JSON shape we want back from Claude.
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "market_mood": {
            "type": "string",
            "description": "One or two sentences on the overall theme of today's news.",
        },
        # One short note per "market watch" ticker (see watchlist.py).
        "watchlist_notes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["ticker", "note"],
                "additionalProperties": False,
            },
        },
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string"},
                    "company": {"type": "string"},
                    "direction": {"type": "string", "enum": ["bullish", "bearish"]},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                    "reason": {"type": "string"},
                    # Numbers of the headlines this idea came from (1 = first
                    # headline in the list). The dashboard uses them to show
                    # the right article and photo next to each pick.
                    "sources": {"type": "array", "items": {"type": "integer"}},
                    **IDEA_FIELDS,
                },
                "required": ["ticker", "company", "direction", "confidence", "reason", "sources", *IDEA_FIELDS],
                "additionalProperties": False,
            },
        },
        # The "In 60 seconds" box at the top of the Today tab.
        "summary": {
            "type": "object",
            "properties": {
                "big_story": {"type": "string"},
                "top_pick": {"type": "string"},
                "watch": {"type": "string"},
            },
            "required": ["big_story", "top_pick", "watch"],
            "additionalProperties": False,
        },
        # What Claude learned from its own track record, and how it adjusted.
        "self_check": {
            "type": "string",
            "description": "One or two sentences on what the recent track record suggests and how it shaped today's picks.",
        },
        # The "Top 5 ideas of the day": the ideas Claude believes in most
        # (bullish or bearish), ranked best first, with a longer explanation.
        "top_buys": {
            "type": "array",
            "items": TOP_IDEA,
        },
        # Claude's next-best ideas, used to fill the Top 5 if one is removed
        # by the house rules (see apply_rules below). Same shape as top_buys.
        "backups": {"type": "array", "items": TOP_IDEA},
    },
    "required": ["market_mood", "picks", "watchlist_notes", "top_buys", "backups", "self_check", "summary"],
    "additionalProperties": False,
}


def _format_headlines(headlines):
    """Turn the list of headline dicts into one numbered block of text."""
    lines = []
    for i, h in enumerate(headlines, start=1):
        about = f" (about {h['about']})" if h.get("about") else ""
        line = f"{i}. [{h['time']}] ({h['source']}){about} {h['headline']}"
        if h["summary"]:
            line += f"\n   {h['summary']}"
        lines.append(line)
    return "\n".join(lines)


def analyze_headlines(headlines, api_key, watchlist=None, track_record=None, market_data=None,
                      recent_picks=None, blocked=None, avoid_top_theme=None, recently_removed=None,
                      max_swing=None):
    """
    Returns Claude's answer as a dict: {"market_mood": "...", "picks": [
    {ticker, company, direction, confidence, reason, sources}, ... ]}
    where "sources" are the numbers (starting at 1) of the headlines used,
    plus "watchlist_notes": [ {ticker, note}, ... ] for the watchlist tickers,
    plus "top_buys": up to 5 ranked ideas (bullish or bearish) {ticker, company,
    direction, confidence, pitch, why, risks, watch, sources}, "backups" (the
    next-best ideas, same shape), "self_check" (what Claude took from its
    track record) and "summary". Run apply_rules() on it next.

    track_record    - text from track_record.build_track_record() (optional)
    market_data     - text from market_data.format_market_data() (optional)
    recent_picks    - text listing the last few days' picks (optional)
    blocked         - tickers that may not be picked today (recent picks)
    avoid_top_theme - a theme today's #1 idea shouldn't come from (optional)
    recently_removed - {ticker: why} for stocks the rules removed lately (optional)
    max_swing       - today's jumpiness limit in % a day (see jumpy_limit; default 3)

    Raises an exception if Claude can't be reached or declines to answer,
    so the caller can report it.
    """
    client = anthropic.Anthropic(api_key=api_key)
    model = os.getenv("CLAUDE_MODEL") or DEFAULT_MODEL

    user_message = (
        "Here are the latest headlines. Suggest stock ideas based on them.\n\n"
        + _format_headlines(headlines)
    )
    if watchlist:
        user_message += (
            "\n\nMarket watch tickers (write one note for each): "
            + ", ".join(f"{t} ({name})" for t, name in watchlist.items())
        )
    if market_data:
        user_message += "\n\nMarket data (prices, not news):\n" + market_data
    user_message += "\n\nYour track record:\n" + (track_record or "No results yet - this is one of the first runs.")
    if recent_picks:
        user_message += "\n\nYour recent picks:\n" + recent_picks
    if blocked:
        user_message += "\n\nBlocked tickers (picked recently, do NOT pick today): " + ", ".join(sorted(blocked))
    if avoid_top_theme:
        user_message += (f"\n\nYour #1 idea was a \"{avoid_top_theme}\" idea on each of the last two days: "
                         "today's #1 idea must come from a different theme.")
    user_message += (f"\n\nToday's jumpiness limit: {max_swing or MAX_DAILY_SWING:.1f}% a day. Any stock that usually "
                     "moves more than that in a day will be removed, so don't suggest one.")
    if recently_removed:
        user_message += ("\n\nRecently removed by the rules (don't suggest these): "
                         + ", ".join(f"{t} ({why})" for t, why in sorted(recently_removed.items())))

    response = client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_message}],
        # "medium" effort keeps costs down while still reasoning carefully.
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
        },
        # If Claude's safety filter ever declines the request, the API
        # automatically retries on a recommended backup model instead of
        # failing. (This needs the "betas" flag below.)
        fallbacks="default",
        betas=["server-side-fallback-2026-07-01"],
    )

    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to analyze today's headlines.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off (hit max_tokens).")

    # With a JSON schema, the answer is a text block containing valid JSON.
    text = next(block.text for block in response.content if block.type == "text")
    result = json.loads(text)

    # Clean up ticker symbols (e.g. " xom" -> "XOM").
    for item in result["picks"] + result.get("watchlist_notes", []) + result.get("top_buys", []) + result.get("backups", []):
        item["ticker"] = item["ticker"].strip().upper().lstrip("$")
    return result


TOP_BUYS_COUNT = 5


def add_top_buys_to_picks(result):
    """
    Makes sure every top idea is also in the normal list of picks, so it gets
    a price, is saved to picks_log.csv and is tracked on the scorecard like
    any other idea. Also keeps at most 5 and drops any whose direction
    clashes with the pick for the same stock.
    """
    by_ticker = {p["ticker"]: p for p in result["picks"]}
    top_buys = []
    for buy in result.get("top_buys", []):
        buy.setdefault("direction", "bullish")
        pick = by_ticker.get(buy["ticker"])
        if pick and pick["direction"] != buy["direction"]:
            continue  # Claude contradicted itself; skip this one
        if any(b["ticker"] == buy["ticker"] for b in top_buys):
            continue  # listed twice
        top_buys.append(buy)
        if len(top_buys) == TOP_BUYS_COUNT:
            break
    for buy in top_buys:
        if buy["ticker"] not in by_ticker:
            new_pick = {
                "ticker": buy["ticker"],
                "company": buy["company"],
                "direction": buy["direction"],
                "confidence": buy["confidence"],
                "reason": buy["pitch"],
                "sources": buy["sources"],
                "theme": buy.get("theme", "Other"),
                "target_pct": buy.get("target_pct"),
                "stop_pct": buy.get("stop_pct"),
            }
            result["picks"].append(new_pick)
            by_ticker[buy["ticker"]] = new_pick
    result["top_buys"] = top_buys
    return result


# Sensible bounds for the price levels, in case Claude's numbers are odd.
MIN_LEVEL_PCT, MAX_LEVEL_PCT = 1.0, 50.0


def add_price_levels(picks, prices):
    """
    Turns each pick's target_pct / stop_pct into actual prices, using the
    price when it was picked. For a bullish call the target is above and the
    "proven wrong" price below; for a bearish call it's the other way round.
    Picks without a price (or without levels) get None.
    """
    for pick in picks:
        price = prices.get(pick["ticker"])
        sign = 1 if pick["direction"] == "bullish" else -1
        for key, direction in (("target", sign), ("stop", -sign)):
            pct = pick.get(f"{key}_pct")
            if price and isinstance(pct, (int, float)):
                pct = min(max(abs(pct), MIN_LEVEL_PCT), MAX_LEVEL_PCT)
                pick[f"{key}_pct"] = round(pct, 1)
                pick[f"{key}_price"] = round(price * (1 + direction * pct / 100), 2)
            else:
                pick[f"{key}_price"] = None
    return picks


# The house rules (see apply_rules): skip stocks that usually move more than
# twice as much in a day as a typical big company, and never let that limit
# drop below 3%. (In calm markets, like October 2026, twice a typical big
# company is about 3%; when the whole market swings, the limit rises with it,
# so ordinary stocks aren't thrown out.)
MAX_DAILY_SWING = 3.0
JUMPY_MULTIPLE = 2


def jumpy_limit(typical_swing):
    """Today's limit in % a day, from a typical big company's daily swing (or 3% if unknown)."""
    if not typical_swing:
        return MAX_DAILY_SWING
    return max(MAX_DAILY_SWING, round(JUMPY_MULTIPLE * typical_swing, 1))


def apply_rules(result, blocked=(), swings=None, avoid_top_theme=None, max_swing=MAX_DAILY_SWING):
    """
    The bot's house rules, applied to Claude's answer. Claude is told about
    them too; this makes sure they're followed.
      1. No repeats: no ticker picked in the last few days (`blocked`).
      2. No jumpy stocks: none that usually move more than `max_swing` % a
         day (see jumpy_limit; `swings` is {ticker: typical daily move in %}
         from prices.py).
         A stock Yahoo has no recent prices for (`None`) is removed too: it
         probably doesn't trade anymore (e.g. it was bought out), so it
         couldn't be bought or scored.
      3. A fresh #1: today's #1 idea doesn't come from `avoid_top_theme` (the
         theme of the #1 idea on each of the last two days), as long as
         another top idea can take its place.
    A top idea that's removed is replaced by Claude's first backup that
    passes. Returns a new result with "dropped": {ticker: why it was removed}.
    """
    result = dict(result)  # a copy, so Claude's original answer isn't changed
    reasons = {t.upper(): "picked in the last few days" for t in blocked}
    swings = swings or {}
    # Only trust a missing price if Yahoo answered for most of the other
    # stocks; if Yahoo is down, nothing is removed for having no price.
    yahoo_working = len([s for s in swings.values() if s is not None]) >= len(swings) / 2
    for ticker, swing in swings.items():
        if swing is None and yahoo_working:
            reasons.setdefault(ticker, "no recent prices, so it may no longer trade")
        elif swing is not None and swing > max_swing:
            reasons.setdefault(ticker, f"too jumpy (usually moves {swing:.1f}% a day)")

    # Every idea Claude gave (backups too), to report what was removed, and
    # its #1 idea, to see whether the rules changed it.
    proposed = {i["ticker"]: i for i in result["picks"] + result.get("top_buys", []) + result.get("backups", [])}
    claudes_first = result["top_buys"][0]["ticker"] if result.get("top_buys") else None

    # 1 and 2: remove repeats and jumpy stocks. The backups go after the top
    # ideas, so they fill any gaps in the Top 5 in Claude's order.
    result["picks"] = [p for p in result["picks"] if p["ticker"] not in reasons]
    candidates = result.get("top_buys", []) + result.pop("backups", [])
    result["top_buys"] = [b for b in candidates if b["ticker"] not in reasons]

    add_top_buys_to_picks(result)

    # 3: a fresh #1.
    top = result["top_buys"]
    if avoid_top_theme and top and top[0].get("theme") == avoid_top_theme:
        other = next((b for b in top[1:] if b.get("theme") != avoid_top_theme), None)
        if other:
            top.remove(other)
            top.insert(0, other)

    # The 60-second summary names the #1 idea; update it if the #1 changed.
    if top and top[0]["ticker"] != claudes_first and result.get("summary"):
        result["summary"] = dict(result["summary"], top_pick=f"{top[0]['company']} ({top[0]['ticker']}): {top[0]['pitch']}")

    final = {p["ticker"] for p in result["picks"]}
    result["dropped"] = {t: reasons[t] for t in proposed if t not in final and t in reasons}
    return result
