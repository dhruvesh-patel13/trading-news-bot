"""Small helpers shared by the news and earnings bots (Python standard library only)."""
import json
import time
import urllib.error
import urllib.request

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


def fetch(url, headers=None, timeout=20, tries=2):
    """GET a URL and return the raw bytes. Retries once on a network error."""
    hdrs = {"User-Agent": BROWSER_UA}
    hdrs.update(headers or {})
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def post_discord(webhook, payload):
    """Send one message to a Discord webhook. Waits and retries if rate limited."""
    body = json.dumps(payload).encode()
    for _ in range(4):
        req = urllib.request.Request(
            webhook,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                # Discord blocks requests without a normal-looking user agent.
                "User-Agent": "DiscordBot (trading-news-bot, 1.0)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20):
                time.sleep(1)  # stay well under Discord's 5-per-2-seconds limit
                return
        except urllib.error.HTTPError as e:
            text = e.read()
            if e.code == 429:
                try:
                    wait = float(json.loads(text or b"{}").get("retry_after", 2))
                except ValueError:
                    wait = 2
                time.sleep(min(wait, 30) + 0.5)
                continue
            raise RuntimeError(f"Discord said {e.code}: {text[:300]!r}") from None
    raise RuntimeError("Discord kept rate limiting the webhook")


def embed_size(embed):
    """Characters Discord counts toward its 6,000-per-message embed limit."""
    total = len(embed.get("title", "")) + len(embed.get("description", ""))
    total += len(embed.get("footer", {}).get("text", ""))
    return total
