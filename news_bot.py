#!/usr/bin/env python3
"""Trading news bot: posts BIG stock, crypto and forex headlines to a Discord channel.

Runs every 15 minutes on GitHub Actions. Only big headlines pass the filter, each
story is posted once (remembered in seen.json), and each run posts a few at most.

Test without posting:   python3 news_bot.py --dry-run
Look further back:      python3 news_bot.py --dry-run --hours 24
"""
import html
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from bot_utils import fetch, post_discord

# ---------------- Settings you can change ----------------
MAX_PER_RUN = 4        # most headlines posted in one run (runs every 15 min)
MAX_PER_CATEGORY = 2   # most per category in one run
MAX_AGE_HOURS = 3      # skip stories older than this
BOT_NAME = "Market News"

FEEDS = [
    # (category, source name, RSS link)
    ("Stocks", "CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ("Stocks", "CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
    ("Stocks", "MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines"),
    ("Crypto", "CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Crypto", "Cointelegraph", "https://cointelegraph.com/rss"),
    ("Forex", "FXStreet", "https://www.fxstreet.com/rss/news"),
    ("Forex", "investingLive", "https://investinglive.com/feed/news"),
]

STYLE = {  # (emoji, embed color) per category
    "Stocks": ("📈", 0x2ECC71),
    "Crypto": ("🪙", 0xF7931A),
    "Forex": ("💱", 0x3498DB),
}

# A headline counts as "big" if it matches BIG, or matches both an ASSET and a MOVE.
BIG = re.compile(r"""\b(
    breaking | fomc | powell | rate\s(cut|hike)s? | rate\sdecision
  | (cuts|hikes|raises|lowers|holds)\s(interest\s)?rates
  | cpi | consumer\sprices | jobs\sreport | nonfarm | payrolls | gdp | recession
  | tariffs? | trade\swar | debt\sceiling | government\sshutdown
  | bank\s(failure|collapse|run) | bankruptcy | circuit\sbreaker | trading\shalt(ed)?
  | all[-\s]time\shigh | record\shigh | crash(es|ed)? | plunge[sd]? | plunging | sell-?off | rout
  | worst\s(day|week|month) | best\s(day|week|month) | biggest\s(drop|fall|gain|rally|jump)
  | emergency | opec\+? | etf\s(approval|approved|approves|rejected)
  | hack(ed|s)? | exploit(ed)? | sec\s(sues|charges|approves|rejects|delays)
)\b""", re.I | re.X)

ASSET = re.compile(r"""\b(
    s&p(\s500)? | dow | nasdaq | stocks | wall\sstreet | bitcoin | btc | ether(eum)? | crypto
  | dollar | gold | oil | crude | treasur(y|ies) | yields? | nvidia | apple | microsoft
  | tesla | amazon | meta | alphabet | google
)\b""", re.I | re.X)

MOVE = re.compile(r"""\b(
    soar(s|ed|ing)? | surge[sd]? | surging | tumble[sd]? | tumbling | slump(s|ed)?
  | sinks? | sank | jump(s|ed)? | spike[sd]? | rall(y|ies|ied) | collapse[sd]? | record
)\b""", re.I | re.X)

# Opinion, preview and analyst-note headlines are skipped even if they match above.
SKIP = re.compile(r"""(
    \b(outlook|preview|ahead\sof|in\sfocus|eyes|expectations|bets|could|might|may|what\sto\s(watch|know|expect)
      |explained|analysis|opinion|forecast|prediction|price\sprediction|technical|chart|podcast|newsletter|wrap)\b
  | \s[-–]\s[A-Z][\w&.]+$            # ends with "- MUFG", "– BBH" (a bank's note)
)""", re.I | re.X)
# ----------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
SEEN_FILE = os.path.join(HERE, "seen.json")
TAG_RE = re.compile(r"<[^>]+>")


def clean(text):
    text = html.unescape(TAG_RE.sub(" ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def local(tag):
    return tag.rsplit("}", 1)[-1]


def child_text(el, *names):
    for c in el:
        if local(c.tag) in names and (c.text or "").strip():
            return c.text.strip()
    return ""


def parse_date(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_feed(raw):
    """Read RSS or Atom into a list of stories."""
    root = ET.fromstring(raw)
    stories = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        title = clean(child_text(el, "title"))
        link = child_text(el, "link")
        if not link:  # Atom puts the link in an attribute
            for c in el:
                if local(c.tag) == "link" and c.get("href") and c.get("rel", "alternate") == "alternate":
                    link = c.get("href")
                    break
        if not (title and link):
            continue
        summary = clean(child_text(el, "description", "summary"))
        if summary.lower().startswith(title.lower()):
            summary = summary[len(title):].strip(" -–:")
        stories.append({
            "id": child_text(el, "guid", "id") or link,
            "title": title,
            "link": link.strip(),
            "summary": summary,
            "published": parse_date(child_text(el, "pubDate", "published", "updated", "date")),
        })
    return stories


def score(title):
    """3 = marked breaking, 2 = big event, 1 = big move in a major asset, 0 = skip."""
    if SKIP.search(title):
        return 0
    if title.lower().startswith("breaking"):
        return 3
    if BIG.search(title):
        return 2
    if ASSET.search(title) and MOVE.search(title):
        return 1
    return 0


def words(title):
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 3}


def is_repeat(title, recent_titles):
    """True if this looks like the same story as one already posted (another outlet's copy)."""
    w = words(title)
    if not w:
        return False
    for other in recent_titles:
        o = words(other)
        if o and len(w & o) / len(w | o) >= 0.5:
            return True
    return False


def load_state():
    try:
        with open(SEEN_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def save_state(state, now):
    ids_cutoff = (now - timedelta(days=4)).timestamp()
    titles_cutoff = (now - timedelta(hours=24)).timestamp()
    state["ids"] = {k: t for k, t in state["ids"].items() if t >= ids_cutoff}
    state["titles"] = [[t, s] for t, s in state["titles"] if t >= titles_cutoff]
    with open(SEEN_FILE, "w") as f:
        json.dump(state, f, indent=0, sort_keys=True)


def make_embed(s):
    emoji, color = STYLE[s["category"]]
    embed = {
        "title": s["title"][:256],
        "url": s["link"],
        "color": color,
        "footer": {"text": f"{emoji} {s['category']} · {s['source']}"},
    }
    if s["summary"]:
        summary = s["summary"]
        embed["description"] = summary if len(summary) <= 300 else summary[:297].rsplit(" ", 1)[0] + "…"
    if s["published"]:
        embed["timestamp"] = s["published"].astimezone(timezone.utc).isoformat()
    return embed


def main():
    dry_run = "--dry-run" in sys.argv
    hours = MAX_AGE_HOURS
    if "--hours" in sys.argv:
        hours = float(sys.argv[sys.argv.index("--hours") + 1])
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook and not dry_run:
        sys.exit("Missing DISCORD_WEBHOOK_URL. Add it as a GitHub secret.")

    now = datetime.now(timezone.utc)
    state = load_state()
    first_run = state is None and not dry_run
    state = state or {"ids": {}, "titles": []}

    # 1. Pull every feed. One broken feed never stops the others.
    stories, seen_this_run = [], set()
    for category, source, url in FEEDS:
        try:
            items = parse_feed(fetch(url))
        except Exception as e:  # noqa: BLE001
            print(f"! {source} feed failed: {e}", file=sys.stderr)
            continue
        for s in items:
            if s["id"] in seen_this_run:
                continue
            seen_this_run.add(s["id"])
            s.update(category=category, source=source)
            stories.append(s)

    # 2. First real run: remember everything, post a hello, and stop (no flood of old news).
    if first_run:
        for s in stories:
            state["ids"][s["id"]] = now.timestamp()
        post_discord(webhook, {
            "username": BOT_NAME,
            "content": "✅ **News bot is live.** Big stock, crypto and forex headlines will post here.",
        })
        save_state(state, now)
        print(f"First run: remembered {len(stories)} stories, posted hello.")
        return

    # 3. Keep new, recent, big stories.
    cutoff = now - timedelta(hours=hours)
    fresh = []
    for s in stories:
        if s["id"] in state["ids"] and not dry_run:
            continue
        state["ids"][s["id"]] = now.timestamp()
        if s["published"] and s["published"] < cutoff:
            continue
        s["score"] = score(s["title"])
        if s["score"]:
            fresh.append(s)

    # 4. Pick the best few: big events first, newest first; skip repeats.
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    fresh.sort(key=lambda s: (s["score"], s["published"] or now), reverse=True)
    recent_titles = [t for _, t in state["titles"]]
    picks, per_cat = [], {}
    for s in fresh:
        if len(picks) >= MAX_PER_RUN:
            break
        if per_cat.get(s["category"], 0) >= MAX_PER_CATEGORY:
            continue
        if is_repeat(s["title"], recent_titles):
            continue
        picks.append(s)
        recent_titles.append(s["title"])
        per_cat[s["category"]] = per_cat.get(s["category"], 0) + 1
    picks.sort(key=lambda s: s["published"] or oldest)  # oldest first so the channel reads in order

    if dry_run:
        print(f"{len(stories)} stories pulled, {len(fresh)} passed the 'big' filter, {len(picks)} would post:\n")
        for s in picks:
            when = s["published"].strftime("%b %d %H:%M UTC") if s["published"] else "no time"
            print(f"  [{s['category']} · {s['source']} · {when}] {s['title']}")
        print("\nOther stories that passed the filter (cut by the per-run limits or repeats):")
        for s in fresh:
            if s not in picks:
                print(f"  - [{s['category']}] {s['title']}")
        return

    # 5. Post, then remember.
    error = None
    if picks:
        try:
            post_discord(webhook, {"username": BOT_NAME, "embeds": [make_embed(s) for s in picks]})
            for s in picks:
                state["titles"].append([now.timestamp(), s["title"]])
        except RuntimeError as e:
            error = e
    save_state(state, now)
    print(f"Posted {len(picks) if not error else 0} headline(s).")
    if error:
        sys.exit(f"Posting failed: {error}")


if __name__ == "__main__":
    main()
