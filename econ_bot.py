#!/usr/bin/env python3
"""Weekly economic calendar: posts the week's big US data releases (Fed, inflation, jobs...) as one image.

Posted Sunday evening next to the earnings board. Data: ForexFactory's free weekly feed.
Test without posting:   python3 econ_bot.py --dry-run   (saves econ_preview.png)
"""
import html
import json
import os
import sys
from datetime import date, datetime, timedelta

from bot_utils import fetch, post_discord, post_discord_file
from render import BASE_CSS, FONT_LINK, html_to_png

# ---------------- Settings you can change ----------------
COUNTRIES = {"USD"}            # whose data to show
IMPACTS = {"High", "Medium"}   # which events to show (Low is skipped)
BOT_NAME = "Economic Calendar"
# ----------------------------------------------------------

FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
WIDTH = 1800
HERE = os.path.dirname(os.path.abspath(__file__))

CSS = BASE_CSS + """
body { width: 1800px; } .wrap { padding: 34px; }
.head { display: flex; justify-content: space-between; align-items: flex-end; height: 84px; }
.legend { display: flex; gap: 10px; font-size: 13px; font-weight: 600; color: #aab2c0; }
.pill { display: inline-flex; align-items: center; gap: 7px; padding: 6px 12px; border-radius: 999px; background: #151923; border: 1px solid #242a37; }
.dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; flex: none; }
.high { background: #ef4444; } .medium { background: #f59e0b; }
.board { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin-top: 18px; align-items: stretch; }
.dname { text-align: center; font-size: 20px; font-weight: 800; height: 40px; }
.dname span { font-size: 14px; font-weight: 600; color: #8a93a6; margin-left: 6px; }
.card { background: #f6f7f9; border-radius: 14px; padding: 8px; color: #111827; }
.ev { display: flex; gap: 10px; padding: 10px 8px; border-radius: 10px; min-height: 64px; align-items: flex-start; }
.ev:nth-child(even) { background: #eceef2; }
.ev.big { background: #fde8e8; }
.time { flex: none; white-space: nowrap; font-size: 12px; font-weight: 800; color: #374151; background: #fff; border: 1px solid #e3e6ec;
  border-radius: 7px; padding: 3px 7px; height: 24px; }
.what { flex: 1; min-width: 0; }
.name { font-size: 14px; font-weight: 800; line-height: 1.2; display: flex; gap: 7px; align-items: flex-start; }
.name .dot { margin-top: 5px; }
.nums { font-size: 11.5px; color: #6b7280; margin-top: 4px; font-weight: 600; }
.nums b { color: #374151; }
.none { color: #9ca3af; text-align: center; padding: 22px 0; font-size: 14px; font-weight: 600; }
.card.empty { display: flex; align-items: center; justify-content: center; background: #121722; border: 1px dashed #2a3243; }
.card.empty .none { color: #5f6777; }
.foot { margin-top: 18px; height: 26px; }
"""


def load_week():
    events = json.loads(fetch(FEED))
    keep = []
    for e in events:
        if e.get("country") in COUNTRIES and e.get("impact") in IMPACTS:
            try:
                e["when"] = datetime.fromisoformat(e["date"])  # already US Eastern with offset
            except (KeyError, ValueError):
                continue
            keep.append(e)
    keep.sort(key=lambda e: e["when"])
    return keep


def week_monday(events):
    if events:
        d = events[0]["when"].date()
        return d - timedelta(days=d.weekday()) if d.weekday() < 5 else d + timedelta(days=7 - d.weekday())
    today = date.today()
    return today - timedelta(days=today.weekday())


def is_big(title):
    t = title.lower()
    return any(k in t for k in ("fomc", "federal funds", "cpi", "non-farm", "nonfarm", "unemployment rate", "gdp", "pce", "powell", "interest rate"))


def time_label(e):
    t = e["when"]
    if t.hour == 0 and t.minute == 0:
        return "All day"
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def render(events, monday, out_path):
    days = [monday + timedelta(days=i) for i in range(5)]
    heads, cards, most = [], [], 1
    for d in days:
        evs = [e for e in events if e["when"].date() == d]
        most = max(most, len(evs))
        heads.append(f'<div class="dname">{d.strftime("%A")}<span>{d.strftime("%b")} {d.day}</span></div>')
        rows = []
        for e in evs:
            nums = []
            if e.get("forecast"):
                nums.append(f"Forecast <b>{html.escape(e['forecast'])}</b>")
            if e.get("previous"):
                nums.append(f"Previous <b>{html.escape(e['previous'])}</b>")
            cls = "high" if e["impact"] == "High" else "medium"
            rows.append(f'<div class="ev{" big" if is_big(e["title"]) else ""}"><div class="time">{time_label(e)}</div>'
                        f'<div class="what"><div class="name"><span class="dot {cls}"></span>{html.escape(e["title"])}</div>'
                        f'<div class="nums">{" · ".join(nums)}</div></div></div>')
        cards.append(f'<div class="card">{"".join(rows)}</div>' if rows
                     else '<div class="card empty"><div class="none">Quiet day · no big US data</div></div>')

    page = f"""<!doctype html><html><head><meta charset="utf-8">{FONT_LINK}<style>{CSS}</style></head><body><div class="wrap">
<div class="head"><div><div class="kicker">Economic calendar</div><div class="title">Week of {monday.strftime("%B")} {monday.day}, {monday.year}</div></div>
<div class="legend"><span class="pill"><span class="dot high"></span>High impact</span><span class="pill"><span class="dot medium"></span>Medium impact</span>
<span class="pill">US data · times Eastern</span></div></div>
<div class="board">{"".join(heads)}{"".join(cards)}</div>
<div class="foot"><span>Pink rows move markets most (Fed, inflation, jobs, GDP)</span><span>Data: ForexFactory · Not financial advice</span></div>
</div></body></html>"""
    height = 34 + 84 + 18 + 40 + 16 + most * 72 + 18 + 26 + 34
    return html_to_png(page, WIDTH, height, out_path)


def main():
    dry_run = "--dry-run" in sys.argv
    webhook = os.environ.get("DISCORD_EARNINGS_WEBHOOK_URL", "").strip()
    if not webhook and not dry_run:
        sys.exit("Missing DISCORD_EARNINGS_WEBHOOK_URL. Add it as a GitHub secret.")

    events = load_week()
    monday = week_monday(events)
    friday = monday + timedelta(days=4)
    span = f"{monday.strftime('%b')} {monday.day} – {friday.strftime('%b')} {friday.day}"
    big = [e for e in events if e["impact"] == "High"]
    text = f"🏛️ **Economic calendar · {span}**"
    if big:
        text += "\n**Biggest:** " + ", ".join(f"{e['title']} ({e['when']:%a})" for e in big[:4])
    out = os.path.join(HERE, "econ_preview.png")
    ok = render(events, monday, out)

    if dry_run:
        print(f"Image: {out if ok else 'FAILED'}\n{text}\n{len(events)} events")
        return
    if ok:
        with open(out, "rb") as f:
            post_discord_file(webhook, {"username": BOT_NAME, "content": text}, "economic-calendar.png", f.read())
    else:  # text backup
        lines = [f"`{e['when']:%a} {time_label(e):>8}` {'🔴' if e['impact'] == 'High' else '🟠'} {e['title']}" for e in events]
        post_discord(webhook, {"username": BOT_NAME, "content": (text + "\n" + "\n".join(lines))[:1990]})
    print(f"Posted economic calendar for {span}.")


if __name__ == "__main__":
    main()
