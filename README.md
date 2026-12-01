# Trading news bot

Two Discord posters that run free on GitHub Actions:

- **news_bot.py**: every 15 minutes, posts big stock, crypto and forex headlines (max 4 per run) to the news channel.
- **earnings_bot.py**: every Sunday at 6 PM Eastern, posts next week's earnings board (Mon–Fri, before open / after close, companies worth $1B+, up to 10 per slot) to the earnings channel as one image (drawn by earnings_card.py with headless Chrome, logos from financialmodelingprep.com). Falls back to a text list if the image fails.

## Secrets (repo Settings → Secrets and variables → Actions)
- `DISCORD_WEBHOOK_URL`: webhook for the news channel
- `DISCORD_EARNINGS_WEBHOOK_URL`: webhook for the earnings channel

## Change things
Settings sit at the top of each script (feeds, keywords, how many per run, market-cap cutoff).
Test without posting: `python3 news_bot.py --dry-run --hours 24` or `python3 earnings_bot.py --dry-run` (saves earnings_preview.png).
