#!/usr/bin/env python3
"""Weekly earnings bot: posts the week's big earnings reports to a Discord channel.

Runs Sunday evening on GitHub Actions and posts next week's board (Monday to Friday) as
one image. Run by hand on a weekday and it posts the current week. Data: Nasdaq's free
earnings calendar. If the image can't be drawn, it posts a text list instead.

Test without posting:   python3 earnings_bot.py --dry-run   (also saves earnings_preview.png)
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bot_utils import embed_size, fetch, post_discord, post_discord_file
from earnings_card import render_board

# ---------------- Settings you can change ----------------
MIN_MARKET_CAP = 1e9    # only companies worth $1B or more
PER_SESSION = 10        # most companies shown per slot (before open / after close) per day
TEXT_PER_DAY = 12       # lines per day in the text backup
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
    return name if len(name) <= 34 else name[:33].rstrip() + "…"


def week_days(today):
    """Sat/Sun -> next Mon..Fri. Weekday -> this week's Mon..Fri."""
    monday = today + timedelta(days=7 - today.weekday()) if today.weekday() >= 5 else today - timedelta(days=today.weekday())
    return [monday + timedelta(days=i) for i in range(5)]


def day_reports(day):
    raw = fetch(f"https://api.nasdaq.com/api/calendar/earnings?date={day.isoformat()}", headers=NASDAQ_HEADERS)
    rows = (json.loads(raw).get("data") or {}).get("rows") or []
    for r in rows:
        r["cap"] = money(r.get("marketCap"))
    rows.sort(key=lambda r: r["cap"], reverse=True)
    return rows


def split_sessions(rows):
    """Big companies only, one per company, split into before open / after close (biggest first)."""
    big, names = [], set()
    for r in rows:  # skip a second share class of the same company (BF.A / BF.B)
        n = short_name(r.get("name")).lower()
        if r["cap"] >= MIN_MARKET_CAP and n not in names:
            names.add(n)
            big.append(r)
    bmo = [r for r in big if r.get("time") == "time-pre-market"]
    amc = [r for r in big if r.get("time") == "time-after-hours"]
    for r in big:  # no time given: tag it and put it in the shorter slot
        if r.get("time") not in ("time-pre-market", "time-after-hours"):
            r["tba"] = True
            (bmo if len(bmo) <= len(amc) else amc).append(r)
    bmo.sort(key=lambda r: r["cap"], reverse=True)
    amc.sort(key=lambda r: r["cap"], reverse=True)
    return bmo[:PER_SESSION], amc[:PER_SESSION]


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
    board, embeds, shown_all, failed, total = [], [], [], 0, 0
    for day in days:
        title = day.strftime("%A, %b ") + str(day.day)
        try:
            rows = day_reports(day)
        except Exception as e:  # noqa: BLE001
            print(f"! {day} failed: {e}", file=sys.stderr)
            failed += 1
            board.append((day, [], [], 0))
            embeds.append({"title": title, "description": "Couldn't load this day. Check nasdaq.com/market-activity/earnings.", "color": COLOR})
            continue
        total += len(rows)
        bmo, amc = split_sessions(rows)
        shown = bmo + amc
        shown_all += shown
        extra = len(rows) - len(shown)
        board.append((day, bmo, amc, extra))
        top = sorted(shown, key=lambda r: r["cap"], reverse=True)[:TEXT_PER_DAY]
        embed = {"title": title, "description": "\n".join(line(r) for r in top) or "No big reports.", "color": COLOR}
        if len(rows) > len(top):
            embed["footer"] = {"text": f"+{len(rows) - len(top)} more companies also report"}
        embeds.append(embed)

    if failed == len(days):
        print("Nasdaq's earnings calendar didn't load for any day. Will retry next run.", file=sys.stderr)
        sys.exit(75)  # run_all.TRY_LATER: data source down, not an error

    monday, friday = days[0], days[-1]
    span = f"{monday.strftime('%b')} {monday.day} – {friday.strftime('%b')} {friday.day}"
    top = sorted(shown_all, key=lambda r: r["cap"], reverse=True)[:6]
    tickers = ", ".join(f"`{r['symbol']}`" for r in top)
    image_text = f"📅 **Earnings this week · {span}**" + (f"\n**Biggest:** {tickers}" if top else "")
    subtitle = (f"<b>{total}</b> companies report this week<br>"
                f"Showing the biggest (worth ${MIN_MARKET_CAP / 1e9:.0f}B+), up to {PER_SESSION} per slot")
    image_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "earnings_preview.png")
    week_label = f"Week of {monday.strftime('%B')} {monday.day}, {monday.year}"
    has_image = render_board(board, week_label, subtitle, image_path, short_name)

    if dry_run:
        print(f"Image: {image_path if has_image else 'FAILED (would post text instead)'}")
        print(image_text)
        for day, bmo, amc, extra in board:
            print(f"  {day:%a}: before {[r['symbol'] for r in bmo]} | after {[r['symbol'] for r in amc]} | +{extra}")
        return

    if has_image:
        with open(image_path, "rb") as f:
            post_discord_file(webhook, {"username": BOT_NAME, "content": image_text}, "earnings.png", f.read())
        print(f"Posted earnings image for {span}.")
        return

    # Backup if the image couldn't be drawn. Discord allows 10 embeds and ~6,000 embed characters per message.
    header = f"📅 **Earnings this week · {span}**\n🌅 = before the open, 🌙 = after the close (Eastern)."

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
    print(f"Posted earnings text for {span}.")


if __name__ == "__main__":
    main()
