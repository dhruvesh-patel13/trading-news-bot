#!/usr/bin/env python3
"""Earnings reactions: when a big company reports, post beat/miss and how the stock moved.

Runs every 15 min from run_all.py. Takes today's big reporters (Nasdaq calendar), looks for the
Zacks results note in each stock's Nasdaq news feed, and posts one card image to #earnings.
Before-open reports post 6 AM-4 PM ET, after-close reports 4 PM-midnight. Each company posts once.
Test without posting:  python3 reactions_bot.py --dry-run [SYM ...]   (saves reactions_preview.png)
"""
import html
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from bot_utils import fetch, post_discord, post_discord_file
from earnings_bot import NASDAQ_HEADERS, day_reports, short_name
from earnings_card import LOGO_FIX_JS, _logo_data
from render import BASE_CSS, FONT_LINK, html_to_png

# ---------------- Settings you can change ----------------
MIN_MARKET_CAP = 10e9   # only companies worth $10B or more
MAX_PER_POST = 9        # most companies in one image (the rest wait for the next run)
BOT_NAME = "Earnings Reactions"
# ----------------------------------------------------------

ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "reactions.json")
SESSION = {"time-pre-market": "Before open", "time-after-hours": "After close"}

CSS = BASE_CSS + """
.wrap { padding: 34px; }
.head { display: flex; justify-content: space-between; align-items: flex-end; height: 84px; }
.sub { font-size: 14px; color: #9aa3b5; font-weight: 600; text-align: right; }
.grid { display: grid; gap: 14px; margin-top: 18px; }
.tile { background: #f6f7f9; border-radius: 16px; padding: 18px; height: 236px; color: #111827; display: flex; flex-direction: column; }
.top { display: flex; align-items: center; gap: 12px; }
.logo { width: 48px; height: 48px; border-radius: 12px; background: #fff; flex: none; display: flex; align-items: center;
  justify-content: center; overflow: hidden; box-shadow: inset 0 0 0 1px #e3e6ec; }
.logo img { width: 38px; height: 38px; object-fit: contain; }
.logo.letter { background: #dfe3ea; color: #3b4456; font-weight: 800; font-size: 20px; box-shadow: none; }
.logo.dark { background: #1d2433; box-shadow: none; }
.who { flex: 1; min-width: 0; }
.nm { font-size: 18px; font-weight: 800; letter-spacing: -.01em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tk { font-size: 12px; font-weight: 700; color: #6b7280; margin-top: 2px; letter-spacing: .04em; }
.badge { font-size: 13px; font-weight: 800; letter-spacing: .1em; padding: 6px 11px; border-radius: 8px; color: #fff; }
.b-beat { background: #16a34a; } .b-miss { background: #dc2626; } .b-mixed { background: #d97706; } .b-inline { background: #6b7280; }
.move { margin-top: 14px; font-size: 44px; font-weight: 800; letter-spacing: -.03em; line-height: 1; }
.when { font-size: 13px; font-weight: 700; color: #6b7280; margin-top: 6px; text-transform: uppercase; letter-spacing: .08em; }
.stats { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: auto; }
.stat { background: #fff; border: 1px solid #e3e6ec; border-radius: 10px; padding: 8px 12px; }
.stat .l { font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: .08em; }
.stat .v { font-size: 18px; font-weight: 800; margin-top: 2px; }
.foot { margin-top: 18px; height: 26px; }
"""


def load_done(today):
    try:
        with open(STATE) as f:
            s = json.load(f)
        return set(s.get("done", [])) if s.get("date") == today else set()
    except (FileNotFoundError, ValueError):
        return set()


def save_done(today, done):
    with open(STATE, "w") as f:
        json.dump({"date": today, "done": sorted(done)}, f, indent=1)


def find_result(sym, since):
    """Zacks note in the stock's Nasdaq feed -> (eps_surprise, revenue_surprise or None), else None."""
    try:
        feed = fetch(f"https://www.nasdaq.com/feed/rssoutbound?symbol={sym}", timeout=12, tries=1).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return None
    tag = re.escape(f"({sym})")
    for item in re.findall(r"<item>(.*?)</item>", feed, re.S):
        title = (re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", item, re.S) or [None, ""])[1]
        pub = (re.search(r"<pubDate>(.*?)</pubDate>", item) or [None, ""])[1]
        if f"({sym})" not in title or not pub:
            continue
        try:
            when = parsedate_to_datetime(pub)
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        if when < since:
            continue
        desc = (re.search(r"<description>(.*?)</description>", item, re.S) or [None, ""])[1]
        desc = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(desc))))
        m = re.search(tag + r" delivered earnings and revenue surprises of ([+-]?[\d.]+)% and ([+-]?[\d.]+)%", desc)
        if m:
            return float(m.group(1)), float(m.group(2))
        m = re.search(tag + r".{0,80}?earnings surprise of ([+-]?[\d.]+)%", desc)
        if m:
            return float(m.group(1)), None
    return None


def _num(text):
    m = re.search(r"-?[\d,]*\.?\d+", (text or "").replace(",", ""))
    return float(m.group(0)) if m else None


def get_move(sym, now):
    """(percent, label) for the stock's move right now, or (None, label)."""
    mins = now.hour * 60 + now.minute
    try:
        if mins < 9 * 60 + 30 or mins >= 16 * 60:
            kind, label = ("pre", "pre-market") if mins < 9 * 60 + 30 else ("post", "after hours")
            d = json.loads(fetch(f"https://api.nasdaq.com/api/quote/{sym}/extended-trading?markettype={kind}&assetclass=stocks",
                                 headers=NASDAQ_HEADERS, timeout=20, tries=1))["data"] or {}
            cons = (((d.get("infoTable") or {}).get("rows") or [{}])[0]).get("consolidated") or ""
            m = re.search(r"\(([+-]?[\d.]+)%\)", cons)
            if m:
                return float(m.group(1)), label
            price = _num(cons)
            info = json.loads(fetch(f"https://api.nasdaq.com/api/quote/{sym}/info?assetclass=stocks",
                                    headers=NASDAQ_HEADERS, timeout=20, tries=1))["data"] or {}
            close = _num((info.get("secondaryData") or info.get("primaryData") or {}).get("lastSalePrice"))
            if price and close:
                return round((price / close - 1) * 100, 2), label
            return None, label
        info = json.loads(fetch(f"https://api.nasdaq.com/api/quote/{sym}/info?assetclass=stocks",
                                headers=NASDAQ_HEADERS, timeout=20, tries=1))["data"] or {}
        return _num((info.get("primaryData") or {}).get("percentageChange")), "today"
    except Exception:  # noqa: BLE001
        return None, "today"


def verdict(eps, rev):
    vals = [v for v in (eps, rev) if v is not None]
    if all(v >= 0 for v in vals):
        return ("BEAT", "beat") if any(v > 0 for v in vals) else ("IN LINE", "inline")
    if all(v <= 0 for v in vals):
        return "MISS", "miss"
    return "MIXED", "mixed"


def pct(v):
    if v is None:
        return '<span class="flat">—</span>'
    cls = "up" if v > 0 else "down" if v < 0 else "flat"
    return f'<span class="{cls}">{v:+.1f}%</span>'


def render(items, day, out_path):
    n = len(items)
    cols = 1 if n == 1 else 2 if n in (2, 4) else 3
    rows = -(-n // cols)
    width = {1: 760, 2: 1160, 3: 1600}[cols]
    with ThreadPoolExecutor(max_workers=8) as pool:
        logos = dict(zip([r["symbol"] for r in items], pool.map(_logo_data, [r["symbol"] for r in items])))
    tiles = []
    for r in items:
        sym = html.escape(r["symbol"])
        logo = logos.get(r["symbol"])
        logo_html = (f'<div class="logo"><img data-sym="{sym}" src="{logo}"></div>' if logo
                     else f'<div class="logo letter">{sym[:1]}</div>')
        word, cls = verdict(r["eps"], r["rev"])
        mv = r["move"]
        move = (f'<span class="{"up" if mv > 0 else "down" if mv < 0 else "flat"}">{"▲" if mv > 0 else "▼" if mv < 0 else "■"} {abs(mv):.1f}%</span>'
                if mv is not None else '<span class="flat">—</span>')
        tiles.append(f'<div class="tile"><div class="top">{logo_html}<div class="who"><div class="nm">{html.escape(short_name(r.get("name")))}</div>'
                     f'<div class="tk">{sym} · {SESSION.get(r.get("time"), "Reported")}</div></div><div class="badge b-{cls}">{word}</div></div>'
                     f'<div class="move">{move}</div><div class="when">{html.escape(r["label"])}</div>'
                     f'<div class="stats"><div class="stat"><div class="l">EPS vs est.</div><div class="v">{pct(r["eps"])}</div></div>'
                     f'<div class="stat"><div class="l">Revenue vs est.</div><div class="v">{pct(r["rev"])}</div></div></div></div>')
    page = f"""<!doctype html><html><head><meta charset="utf-8">{FONT_LINK}<style>{CSS} body {{ width: {width}px; }}</style></head><body><div class="wrap">
<div class="head"><div><div class="kicker">Earnings reactions</div><div class="title">{day.strftime("%A")}, {day.strftime("%b")} {day.day}</div></div>
<div class="sub">{n} report{"s" if n != 1 else ""} · moves at post time</div></div>
<div class="grid" style="grid-template-columns: repeat({cols}, 1fr)">{"".join(tiles)}</div>
<div class="foot"><span>vs est. = how far results came in above or below Wall St.</span><span>Data: Zacks, Nasdaq · Not financial advice</span></div>
</div><script>{LOGO_FIX_JS}</script></body></html>"""
    height = 34 + 84 + 18 + rows * 236 + (rows - 1) * 14 + 18 + 26 + 34 + 4
    return html_to_png(page, width, height, out_path)


def summary_line(r):
    word, _ = verdict(r["eps"], r["rev"])
    move = f"{'▲' if r['move'] > 0 else '▼'}{abs(r['move']):.1f}% {r['label']}" if r["move"] else "no move yet"
    parts = [f"EPS {r['eps']:+.1f}%"] + ([f"rev {r['rev']:+.1f}%"] if r["rev"] is not None else [])
    return f"**{r['symbol']}** {word.lower()} ({', '.join(parts)}) · {move}"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry_run = "--dry-run" in sys.argv
    webhook = os.environ.get("DISCORD_EARNINGS_WEBHOOK_URL", "").strip()
    if not webhook and not dry_run:
        sys.exit("Missing DISCORD_EARNINGS_WEBHOOK_URL. Add it as a GitHub secret.")
    now = datetime.now(ET)
    today = now.date()
    mins = now.hour * 60 + now.minute

    if args:  # test mode: these tickers, any note from the last 4 days
        rows = [{"symbol": s.upper(), "name": s.upper(), "time": ""} for s in args]
        since, done = now - timedelta(days=4), set()
    else:
        if now.weekday() >= 5 or mins < 6 * 60:
            print("Reactions: outside report hours.")
            return
        done = load_done(today.isoformat())
        try:
            reports = day_reports(today)
        except Exception as e:  # noqa: BLE001  Nasdaq slow or blocking: skip this run, try again next time
            print(f"Reactions: Nasdaq calendar unavailable ({e}); skipping this run.")
            return
        names, rows = set(), []
        for r in reports:
            n = short_name(r.get("name")).lower()
            open_now = {"time-pre-market": mins < 16 * 60, "time-after-hours": mins >= 16 * 60}.get(r.get("time"), True)
            if r["cap"] >= MIN_MARKET_CAP and n not in names and r["symbol"] not in done and open_now:
                names.add(n)
                rows.append(r)
        since = datetime.combine(today, datetime.min.time(), ET)
    if not rows:
        print("Reactions: nothing waiting.")
        return

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda r: find_result(r["symbol"], since), rows))
    found = [r for r, res in zip(rows, results) if res][:MAX_PER_POST]
    for r, res in zip(rows, results):
        if res:
            r["eps"], r["rev"] = res
    if not found:
        print(f"Reactions: no results out yet for {len(rows)} companies.")
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        for r, (mv, label) in zip(found, pool.map(lambda r: get_move(r["symbol"], now), found)):
            r["move"], r["label"] = mv, label

    text = "📣 **Earnings reactions**\n" + "\n".join(summary_line(r) for r in found)
    out = os.path.join(HERE, "reactions_preview.png")
    ok = render(found, today, out)
    if dry_run:
        print(f"Image: {out if ok else 'FAILED'}\n{text}")
        return
    if ok:
        with open(out, "rb") as f:
            post_discord_file(webhook, {"username": BOT_NAME, "content": text[:1990]}, "earnings-reactions.png", f.read())
    else:
        post_discord(webhook, {"username": BOT_NAME, "content": text[:1990]})
    save_done(today.isoformat(), done | {r["symbol"] for r in found})
    print(f"Posted reactions for {', '.join(r['symbol'] for r in found)}.")


if __name__ == "__main__":
    main()
