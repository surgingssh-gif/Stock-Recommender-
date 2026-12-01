# Daily Stock News Bot

Every weekday morning this bot:

1. Reads the latest world and business headlines (from **Finnhub**)
2. Asks **Claude** which stocks the news could move, and why (one API call per day)
3. Looks up each stock's current price (with **yfinance**)
4. Saves every idea to `picks_log.csv` so you can check later how they did
5. Sends you a short list in **Discord**
6. Updates a **dashboard web page** (styled like a newspaper) with every pick and a running scorecard

> This is a research tool, not a trading bot. It never buys or sells anything.
> Ideas for research only, not financial advice.

Example message:

```
📈 Daily Stock Ideas - 2026-09-22
Energy is in focus after an OPEC supply cut.

🟢 ▲ XOM (Exxon Mobil) - bullish, medium confidence, $158.95
> Higher oil prices tend to lift oil producers' profits.

🔴 ▼ DAL (Delta Air Lines) - bearish, low confidence, $52.10
> Jet fuel is a big cost for airlines, so an oil jump can hurt margins.

Ideas for research only, not financial advice.
```

---

## What each file does

| File | What it does |
|---|---|
| `main.py` | The main script. Runs all the steps in order. |
| `news.py` | Gets headlines from Finnhub. |
| `analyzer.py` | Sends the headlines to Claude and gets stock ideas back. |
| `prices.py` | Looks up stock prices. |
| `picks_log.py` | Adds each pick to `picks_log.csv`. |
| `discord_notify.py` | Builds the message and posts it to Discord. |
| `track_record.py` | Sums up how the bot's recent calls did, so Claude can learn from them. |
| `market_data.py` | Gets the market's biggest movers and pre-market moves from Yahoo. |
| `logos.py` | Looks up company logos (once per company) for the dashboard. |
| `watchlist.py` | The "Market watch" stocks shown on the Stock Charts tab every day. Edit it to add or remove stocks. |
| `recap.py` | The evening recap: after the market closes, posts how the day's picks moved (and a weekly report card on Fridays). |
| `alerts.py` | Big-move alerts: pings Discord when a recent pick has moved 5% or more. |
| `build_dashboard.py` | Scores every pick against the latest prices and writes the dashboard data (`docs/data.js`). |
| `docs/` | The dashboard web page (`index.html`, `app.js`) and its data. |
| `data/days/` | One file per day with extra details: market mood, confidence, and the headlines Claude read (with links and photos). |
| `.github/workflows/daily.yml` | Tells GitHub to run the bot every weekday morning. |
| `.github/workflows/alerts.yml` | Checks for big moves every hour while the market is open. |
| `.github/workflows/recap.yml` | Tells GitHub to send the evening recap every weekday after the close. |
| `tests/test_bot.py` | Automatic checks that use fake data, so no keys are needed. |
| `.github/workflows/tests.yml` | Runs those checks on GitHub whenever the code changes. |

If something breaks (for example, Finnhub is down), the bot still sends a
message with whatever it has, plus a note saying what failed. The backup start
times try again, but only the first try that day sends the bad news. If a run
crashes outright, Discord gets a short warning with a link to the run's log.

---

## Setup, step by step

### Step 1: Get your 3 keys

You need three secret values. Keep them private, like passwords.

**A) Finnhub API key (free)**
1. Go to https://finnhub.io and click **Get free API key**.
2. Sign up, then open your **Dashboard**.
3. Copy the long code next to **API Key**.

**B) Anthropic (Claude) API key**
1. Go to https://console.anthropic.com and sign up or log in.
2. Click **Settings** > **Billing** and add a small amount of credit ($5 is plenty to start).
3. Click **Settings** > **API Keys** > **Create Key**. Name it `stock-bot`.
4. Copy the key (it starts with `sk-ant-`). **It's only shown once**, so paste it somewhere safe.

**C) Discord webhook URL**
1. In Discord, pick (or create) the channel where you want the messages.
2. Hover over the channel name and click the ⚙️ gear (**Edit Channel**).
3. Click **Integrations** > **Webhooks** > **New Webhook**.
4. Click the new webhook, then **Copy Webhook URL**.

### Step 2: Run it on your computer (optional but recommended)

Open a terminal in the project folder and type:

```bash
pip install -r requirements.txt
```

Then make your private settings file:

1. Make a copy of `.env.example` and name the copy `.env`
   (Mac/Linux: `cp .env.example .env` / Windows: `copy .env.example .env`).
2. Open `.env` and paste your three keys in place of the `paste-your-...` text.

`.env` is listed in `.gitignore`, so it will **never** be uploaded to GitHub.

Test it **without** posting to Discord and without writing to the log:

```bash
python main.py --dry-run
```

You should see the message printed in your terminal. When it looks good, do a real run:

```bash
python main.py
```

Check your Discord channel. The message should be there.

### Step 3: Make it run automatically on GitHub

GitHub can run the bot for you every weekday, even when your computer is off.

1. On GitHub, open this repository.
2. Click **Settings** (top menu) > **Secrets and variables** (left side) > **Actions**.
3. Click **New repository secret** and add each of these (name must match exactly):

   | Name | Value |
   |---|---|
   | `FINNHUB_API_KEY` | your Finnhub key |
   | `ANTHROPIC_API_KEY` | your Claude key |
   | `DISCORD_WEBHOOK_URL` | your Discord webhook URL |

4. **Make sure this code is on your default branch** (usually `main`). GitHub only
   runs schedules from the default branch. You can see which branch is the default
   under **Settings** > **General** > **Default branch**.
5. Test it: click the **Actions** tab > **Daily stock ideas** > **Run workflow** > **Run workflow**.
   After about a minute, you should see a green check and a Discord message.

From then on it runs automatically before the market opens, Monday to Friday.
GitHub often starts scheduled runs late (sometimes by hours), so each automatic run
has several start times (for the morning run: 6:07, 7:07, 8:07 and 9:07 AM New York
time in summer). The first one that actually runs does the work, and the others see
it's done and stop. The evening recap works the same way (5:07-7:07 PM), and the
big-move check tries every 20 minutes during the day. The **Run workflow** button
always runs, even if today's run already happened.

Each run also saves `picks_log.csv` back into the repository, so the log builds up over time.

### Step 4: Turn on the dashboard web page

The dashboard is a free web page hosted by GitHub (a feature called GitHub Pages).
You only set this up once:

1. On GitHub, open this repository and click **Settings**.
2. On the left, click **Pages**.
3. Under **Build and deployment** > **Source**, choose **Deploy from a branch**.
4. Under **Branch**, choose `main` and the folder `/docs`, then click **Save**.
5. Wait a minute or two, then refresh that page. A link appears at the top, like
   `https://<your-username>.github.io/Stock-Recommender-/`. Bookmark it.

The page updates itself after every weekday run. Note: anyone with the link can
see it (your API keys are never on it).

To preview it on your computer, run `python build_dashboard.py`, then double-click
`docs/index.html` to open it in your browser.

**News tab:** the stories behind today's picks lead the page as "Top stories", each
with the company's logo, name and 3-month move. Logos come from Finnhub and are
looked up once per company by the morning run (saved in `data/logos.json`). Funds
and companies without a logo show a ticker tile.
Below that, every other headline is listed newest first, grouped by day, with filters
for "Behind the picks" and "Company news". Filings (like UK "Form 8.3" notices),
podcasts and non-English stories are filtered out, both on the page and before the
news goes to Claude.

**Top 5 ideas of the day:** the Today tab starts with the 5 ideas Claude believes in
most, ranked. They can be bullish or bearish (▼ = the bot expects the stock to fall).
Click **Show more info** on any of them to see why it could work, what could go
wrong, what to watch next, and the news story behind it. Every top idea is also saved
to `picks_log.csv`, so the scorecard tracks them too. The Results tab has a **How the
Top 5 Did** section comparing them with the other picks, and The Record can be
filtered to **Top 5 ideas only**.

**How the bot avoids common mistakes:** each morning Claude also sees the **market
backdrop** (the S&P 500's and each sector's recent moves), **its own recent picks**
(any stock picked in the last 3 run-days is blocked, and the code removes any repeat
that slips through), and guidance to favor effects that are still unfolding over news
the market has already priced in. Its track record shows how each kind of call has
done, all-time and over the last 10 run-days, so it can notice when a theme stops
working. After Claude answers, the code also enforces a few **house rules**
(see `apply_rules` in `analyzer.py`):

- **No repeats:** no stock picked in the last 3 run-days.
- **No very jumpy stocks:** none that usually move more than twice as much in a
  day as a typical big company (never less than 3%), like speculative quantum or
  space stocks, which caused the bot's biggest losses. In a calm market that's
  about 3% a day; when the whole market swings, the limit rises with it.
- **A fresh #1:** if the #1 idea came from the same theme two days running, the
  next day's #1 comes from a different one.
- **Only stocks that still trade:** a stock Yahoo has no recent prices for (for
  example one that was bought out) is removed, since it couldn't be scored.

Claude also gives up to 5 backup ideas, which fill the Top 5 if a rule removes one.
What the rules removed is saved in each day's file in `data/days/`, and Claude is
told about the last few days' removals so it doesn't suggest them again.
The rules started on Nov 5, 2026; the vs. S&P 500 tab compares the calls made
before and after.

**Getting around:** the strip under the menu shows how the big market funds and
stocks moved on the latest day. Click any of them for its chart. Use **Find a stock**
(top right) to open any stock's chart, and the ‹ › buttons in the chart popup to
flip through them. The daily Discord message links to the dashboard. To use a
different address, add a `DASHBOARD_URL` secret.

**Fact sheets and My Stocks:** every chart popup has a fact sheet from Yahoo Finance
(company size, P/E ratio, 52-week range, dividend, analysts' price target). Tap the ☆
on any stock to add it to **My Stocks**. Starred stocks lead the markets strip and
have their own view on the Stock Charts tab. Stars are saved in your browser, so
each device keeps its own list.

**Targets and "proven wrong" prices:** every idea comes with a 🎯 target price and a
🛑 price where the idea is proven wrong (Claude picks them as percent moves from the
pick price, sized to how much that stock usually moves). They show on the Today tab,
in the chart popup (as dashed lines) and in Discord, and the hourly check pings you
once when either one is reached.

**Themes and hold periods:** each idea is tagged with the kind of news behind it (Oil &
energy, AI & tech, Mergers & deals...). The Results tab shows which themes the bot
reads best, and "How Long Should You Hold?" scores every call 1 day, 1 week and
1 month after it was made. Claude sees both in its track record. The Record tab can
be filtered by theme.

**In 60 seconds:** the top of the Today tab has a three-line summary: the big story,
the top pick, and what to watch today.

**Big-move alerts:** every hour while the market is open, the bot checks its picks
from the last 5 days it ran. If one has moved 5% or more since it was picked, you get
a Discord ping saying whether the move is with or against the call. It pings again
only if the move keeps growing (10%, 15%...). To change the 5%, edit `ALERT_STEP` in
`alerts.py`. To test it: **Actions** tab > **Big-move alerts** > **Run workflow**.

**How the bot learns:** each morning Claude also gets (1) company news for the
market-watch stocks and anything picked in the last 5 days, (2) the market's biggest
gainers, losers and most-traded stocks, plus pre-market moves, and (3) its own track
record: which recent calls were right or wrong. It writes a one-line **self-check**
about what it learned, which appears on the Today tab and in Discord. All of this is
still one Claude request, and it adds about 2-3 cents a day. If any of the extras
fail, the bot carries on without them and says so in the message.

**Sectors and Coming Up:** the bottom of the Today tab has a heat map of the 11 market
sectors (switch between day, week, month and 3 months) and a calendar of upcoming
earnings dates and Fed meetings. The sector list and Fed dates live in `watchlist.py`.
Add next year's Fed dates there each December.

**Evening recap:** every weekday at about 5:15 PM New York time (4:15 PM in winter),
a second automatic run (or, if GitHub starts it late, the next one after midnight)
posts how the ideas you could have bought at that morning's
opening bell actually moved (a pick made after 9:30 AM is recapped the next evening,
since that's when it could first be bought) and refreshes the dashboard with
closing prices. On Fridays it adds a week-in-review report card.
The Results tab keeps a **Weekly Report Card** for every week, graded A-F on the
share of calls that were right. The Results tab also runs **The $10,000 Test**: what
$10,000 would be worth if you'd split it across each day's Top 5 (held until the next
Top 5), next to just buying the S&P 500 and next to a random Top 5. It ignores trading
costs and taxes, so treat it as a rough check.

**Is it skill or luck?** The vs. S&P 500 tab answers this two ways:

- **Skill or Luck?** counts the days the calls beat the S&P 500 (each day once, since
  one story can move several calls) and works out how often a coin flip each day
  would do that well, plus how many winning days it would take to rule luck out.
- **Bot vs. Random Picks** matches each day's Top 5 with stocks drawn at random from
  60 big US companies (`RANDOM_UNIVERSE` in `watchlist.py`), with the same mix of
  bullish and bearish calls, bought at the same opening bell. Each day's draw is
  seeded with the date, so it never changes. Because one draw can be lucky too, the
  bot is also compared with 1,000 random draws: beating about half is what luck
  gives; beating nearly all of them would be a sign of real skill. (The draws come
  from big companies only, so a stretch where big companies beat smaller ones counts
  against the bot.)

To test the recap: **Actions** tab > **Evening recap** >
**Run workflow**. To preview it on your computer: `python recap.py --dry-run`.

**How the scorecard works:** each pick is scored from the **opening price** on the
first trading day after it was made, because that's the earliest you could actually
have bought it. The bot runs before the market opens, so that's usually the same day.
Scoring from the night before would give the bot credit for overnight jumps nobody
could have caught. A bullish call is "right so far" if the stock is up since then; a
bearish call if it's down. **Beat the S&P 500** also checks whether the call did
better than simply buying the S&P 500 (SPY) at the same open. New picks show
"Too early to tell" until the next market close.

---

## Changing things

- **Run time:** edit the `cron:` line in `.github/workflows/daily.yml`. The time is in UTC.
  `"30 12 * * 1-5"` means 12:30 UTC, Monday (1) to Friday (5).
- **Claude model:** the default is `claude-opus-5`. To use a cheaper model, add
  `CLAUDE_MODEL=claude-sonnet-5` to `.env`, and add a GitHub secret named
  `CLAUDE_MODEL` with the same value.
- **Number of headlines:** change `MAX_HEADLINES` in `news.py`.
- **What Claude looks for:** edit `SYSTEM_PROMPT` in `analyzer.py`.
- **Market watch stocks:** edit `watchlist.py` (one line per stock: `"TICKER": "Name",`). Claude
  writes a one-sentence note for each one in the same daily request.

## Cost

Finnhub, yfinance, Discord and GitHub Actions are free for this use.
Claude is the only paid part: one request per weekday with about 60 headlines.
That usually costs around 8-15 cents per run, which adds up to roughly $2-4
a month on `claude-opus-5`, and less on `claude-sonnet-5`. You can see exact usage at
https://console.anthropic.com under **Usage**.

## Running the tests

```bash
pip install pytest
python -m pytest
```

These use fake data, so they don't need keys and don't cost anything. GitHub also
runs them automatically whenever the code changes (the **Tests** workflow), so a
mistake shows up as a red ✗ before it can break the bot.

## Troubleshooting

| Problem | What to check |
|---|---|
| `FINNHUB_API_KEY is not set` | Is the `.env` file named exactly `.env` (not `.env.txt`)? On GitHub, is the secret added? |
| `News (Finnhub) failed: 401` | The Finnhub key is wrong. Copy it again from your dashboard. |
| `Analysis (Claude) failed: Error code: 401 ... invalid x-api-key` | The Anthropic key was deleted or turned off. Make a new one at console.anthropic.com > **API Keys**, then update the `ANTHROPIC_API_KEY` secret on GitHub. |
| `Analysis (Claude) failed: ... credit balance` | Add credit at console.anthropic.com > Billing. |
| `Discord returned 404` | The webhook was deleted or the URL is wrong. Make a new one. |
| `Couldn't get prices for: XYZ` | Yahoo didn't recognize that ticker. The idea is still logged, just without a price. |
| GitHub run fails at "Save picks_log.csv" | Settings > Actions > General > Workflow permissions > choose **Read and write permissions**. |
