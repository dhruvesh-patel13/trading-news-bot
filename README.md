# Trading bot

Posts to the Virux Discord, free on GitHub Actions. `run_all.py` runs every 15 minutes and decides what's due:

- **News** (`news_bot.py`): big stock, crypto and forex headlines, each once (max 4 per run) → #market-news.
- **Market recap** (`recap_bot.py`): weekdays after 4:10 PM Eastern, one image with index/gold/oil/crypto moves, sparklines, Nasdaq-100 top gainers and losers, crypto Fear & Greed → #market-news.
- **Weekly board** (Sunday 6 PM Eastern): earnings board (`earnings_bot.py` + `earnings_card.py`) and economic calendar (`econ_bot.py`) → #earnings.

Images are HTML drawn by headless Chrome (`render.py`). Logos: financialmodelingprep.com. Data: Nasdaq, CoinGecko, alternative.me, ForexFactory.

## Secrets (repo Settings → Secrets and variables → Actions)
- `DISCORD_WEBHOOK_URL`: news channel · `DISCORD_EARNINGS_WEBHOOK_URL`: earnings channel

## Backup timer (Mac)
`mac_backup.sh` (installed at ~/Library/Scripts/trading-bot-backup.sh, run by launchd `com.virux.trading-bot-backup` every 15 min while the Mac is awake): if GitHub hasn't run the bot in 25+ minutes, it starts a run. Log: ~/Library/Logs/trading-bot-backup.log. Turn off: `launchctl bootout gui/$(id -u)/com.virux.trading-bot-backup`.

## Run by hand
Actions tab → Trading bot → Run workflow → pick news / recap / weekly.
Test locally without posting: `python3 recap_bot.py --dry-run` (also earnings_bot.py, econ_bot.py, news_bot.py).
