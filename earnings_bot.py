#!/usr/bin/env python3
"""Weekly earnings bot: posts the week's big earnings reports to a Discord channel.

Runs Sunday evening on GitHub Actions and covers Monday to Friday. Run by hand on a
weekday and it covers today to Friday. Data: Nasdaq's free earnings calendar.

Test without posting:   python3 earnings_bot.py --dry-run   (also saves earnings_preview.png)
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bot_utils import embed_size, fetch, post_discord, post_discord_file
from earnings_card import render_card

# ---------------- Settings you can change ----------------
MIN_MARKET_CAP = 10e9   # only companies worth $10B or more
MAX_PER_DAY = 12        # biggest names shown per day
BOT_NAME = "Earnings Calendar"
COLOR = 0x9B59B6
# ----------------------------------------------------------

EASTERN = ZoneInfo("America/New_York")
NASDAQ_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}
TIMES = {
    "time-pre-market": "🌅 before open",
    "time-after-hours": "🌙 after close",
}
SUFFIX = re.compile(
    r",?\s+(inc|corp|corporation|co|company|ltd|limited|plc|n\.?v|s\.?a|ag|se|holdings?|group|lp)\.?$", re.I
)


def money(text):
    """'$159,299,879,000' -> 159299879000.0 ; anything else -> 0."""
    digits = re.sub(r"[^\d.]", "", text or "")
    try:
        return float(digits) if digits else 0.0
    except ValueError:
        return 0.0


def short_cap(value):
    if value >= 1e12:
        return f"${value / 1e12:.1f}T"
    return f"${value / 1e9:.0f}B"


def short_name(name):
    name = re.sub(r"\s*\(the\)\s*$", "", (name or "").strip(), flags=re.I)
    for _ in range(3):
        name = SUFFIX.sub("", name).strip()
    return name if len(name) <= 26 else name[:25].rstrip() + "…"


def week_days(today):
    """Sat/Sun -> next Mon..Fri. Weekday -> today..Fri."""
    start = today + timedelta(days=7 - today.weekday()) if today.weekday() >= 5 else today
    return [start + timedelta(days=i) for i in range(5 - start.weekday())]


def day_reports(day):
    raw = fetch(f"https://api.nasdaq.com/api/calendar/earnings?date={day.isoformat()}", headers=NASDAQ_HEADERS)
    rows = (json.loads(raw).get("data") or {}).get("rows") or []
    for r in rows:
        r["cap"] = money(r.get("marketCap"))
    rows.sort(key=lambda r: r["cap"], reverse=True)
    return rows


def line(r):
    parts = [f"**{r['symbol']}** {short_name(r.get('name'))}", TIMES.get(r.get("time"), "⏰ time TBA"), short_cap(r["cap"])]
    eps = (r.get("epsForecast") or "").strip()
    if eps and eps.upper() != "N/A":
        parts.append(f"est EPS {eps}")
    return " · ".join(parts)


def main():
    dry_run = "--dry-run" in sys.argv
    webhook = os.environ.get("DISCORD_EARNINGS_WEBHOOK_URL", "").strip()
    if not webhook and not dry_run:
        sys.exit("Missing DISCORD_EARNINGS_WEBHOOK_URL. Add it as a GitHub secret.")

    days = week_days(datetime.now(EASTERN).date())
    embeds, biggest, failed, card_days, card_extra = [], [], 0, [], []
    for day in days:
        title = day.strftime("%A, %b ") + str(day.day)
        try:
            rows = day_reports(day)
        except Exception as e:  # noqa: BLE001
            print(f"! {day} failed: {e}", file=sys.stderr)
            failed += 1
            card_days.append((day, []))
            card_extra.append(0)
            embeds.append({"title": title, "description": "Couldn't load this day. Check nasdaq.com/market-activity/earnings.", "color": COLOR})
            continue
        big, names = [], set()
        for r in rows:  # skip a second share class of the same company (BF.A / BF.B)
            n = short_name(r.get("name")).lower()
            if r["cap"] >= MIN_MARKET_CAP and n not in names:
                names.add(n)
                big.append(r)
        shown = big[:MAX_PER_DAY]
        biggest += shown
        embed = {
            "title": title,
            "description": "\n".join(line(r) for r in shown) or "No big reports.",
            "color": COLOR,
        }
        extra = len(rows) - len(shown)
        card_days.append((day, shown))
        card_extra.append(extra)
        if extra > 0:
            embed["footer"] = {"text": f"+{extra} smaller or extra companies also report"}
        embeds.append(embed)

    if failed == len(days):
        sys.exit("Nasdaq's earnings calendar didn't load for any day.")

    first, last = days[0], days[-1]
    span = f"{first.strftime('%b')} {first.day}" + (f" – {last.strftime('%b')} {last.day}" if last != first else "")
    top = sorted(biggest, key=lambda r: r["cap"], reverse=True)[:6]
    header = (
        f"📅 **Earnings this week · {span}**\n"
        f"Companies worth $10B+. 🌅 = before the open, 🌙 = after the close (Eastern)."
    )
    if top:
        header += "\n**Biggest:** " + ", ".join(r["symbol"] for r in top)
    image_text = f"📅 **Earnings this week · {span}**"
    if top:
        image_text += "\n**Biggest:** " + ", ".join(f"`{r['symbol']}`" for r in top)
    year = last.year
    image_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "earnings_preview.png")
    has_image = render_card(card_days, f"{span}, {year}", image_path, short_name, card_extra)

    if dry_run:
        print(f"Image: {image_path if has_image else 'FAILED (would post text instead)'}\n")
        print(header + "\n")
        for e in embeds:
            print(f"== {e['title']} ==\n{e['description']}")
            if e.get("footer"):
                print(f"   ({e['footer']['text']})")
            print()
        return

    if has_image:
        with open(image_path, "rb") as f:
            post_discord_file(webhook, {"username": BOT_NAME, "content": image_text}, "earnings.png", f.read())
        print(f"Posted earnings image for {span}.")
        return

    # Backup if the image couldn't be drawn. Discord allows 10 embeds and ~6,000 embed characters per message, so split if needed.
    def send(content, batch):
        payload = {"username": BOT_NAME, "embeds": batch}
        if content:
            payload["content"] = content
        post_discord(webhook, payload)

    batch, size, content = [], len(header), header
    for e in embeds:
        if batch and (len(batch) == 10 or size + embed_size(e) > 5500):
            send(content, batch)
            batch, size, content = [], 0, ""
        batch.append(e)
        size += embed_size(e)
    send(content, batch)
    print(f"Posted earnings for {span}.")


if __name__ == "__main__":
    main()
