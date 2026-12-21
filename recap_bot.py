#!/usr/bin/env python3
"""Daily market recap: after the close, posts one image with how the market moved today.

Tiles: S&P 500, Nasdaq 100, Dow, Russell 2000, gold, oil (via their big ETFs), Bitcoin, Ethereum,
each with a sparkline. Plus the top gainers and losers among US stocks worth $10B+ and the crypto Fear & Greed score.
Data: Yahoo Finance (yahoo.py; Nasdaq's API started blocking scripts in Dec 2026), CoinGecko, alternative.me.

Test without posting:   python3 recap_bot.py --dry-run   (saves recap_preview.png)
"""
import html
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from bot_utils import fetch, post_discord, post_discord_file
from earnings_card import LOGO_FIX_JS, _logo_data
from render import BASE_CSS, FONT_LINK, html_to_png
import yahoo

BOT_NAME = "Market Recap"
EASTERN = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
YH = yahoo.Yahoo(pause=0.1)
MOVER_CAP = 10e9  # movers: US-listed stocks worth $10B+

ETFS = [("SPY", "S&P 500"), ("QQQ", "Nasdaq 100"), ("DIA", "Dow Jones"), ("IWM", "Russell 2000"),
        ("GLD", "Gold"), ("USO", "Oil")]
COINS = [("bitcoin", "BTC", "Bitcoin"), ("ethereum", "ETH", "Ethereum")]
WIDTH = 1600

CSS = BASE_CSS + """
body { width: 1600px; } .wrap { padding: 34px; }
.head { display: flex; justify-content: space-between; align-items: flex-end; height: 84px; }
.fg { width: 330px; background: #121722; border: 1px solid #222a39; border-radius: 14px; padding: 12px 16px; }
.fg .lbl { font-size: 12px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: #8a93a6; display: flex; justify-content: space-between; }
.fg .val { font-size: 22px; font-weight: 800; margin-top: 2px; }
.bar { height: 8px; border-radius: 99px; margin-top: 8px; position: relative;
  background: linear-gradient(90deg, #dc2626, #f59e0b 35%, #eab308 50%, #84cc16 65%, #16a34a); }
.bar i { position: absolute; top: -4px; width: 4px; height: 16px; border-radius: 3px; background: #fff; box-shadow: 0 0 0 2px #0b1020; }
.tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-top: 22px; }
.tile { background: #121722; border: 1px solid #1f2633; border-radius: 16px; padding: 16px 18px 12px; }
.tname { font-size: 15px; font-weight: 700; color: #c7cede; display: flex; justify-content: space-between; align-items: center; }
.tag { font-size: 11px; font-weight: 700; color: #7d8696; background: #1a2030; padding: 3px 7px; border-radius: 6px; letter-spacing: .04em; }
.pct { font-size: 34px; font-weight: 800; letter-spacing: -.02em; margin-top: 6px; }
.px { font-size: 14px; font-weight: 600; color: #8a93a6; margin-top: 2px; }
.spark { margin-top: 8px; display: block; }
.up { color: #22c55e; } .down { color: #f43f5e; } .flat { color: #9ca3af; }
.movers { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 12px; }
.mv { background: #f6f7f9; border-radius: 16px; padding: 14px 16px 8px; color: #111827; }
.mvh { font-size: 13px; font-weight: 800; letter-spacing: .1em; text-transform: uppercase; margin-bottom: 6px; display: flex; gap: 8px; align-items: center; }
.mvh.g { color: #15803d; } .mvh.l { color: #be123c; }
.row { display: flex; align-items: center; gap: 12px; height: 52px; border-top: 1px solid #e6e8ed; }
.row:first-of-type { border-top: 0; }
.logo { width: 36px; height: 36px; border-radius: 10px; background: #fff; flex: none; display: flex; align-items: center; justify-content: center; overflow: hidden; box-shadow: inset 0 0 0 1px #e3e6ec; }
.logo img { width: 28px; height: 28px; object-fit: contain; }
.logo.letter { background: #dfe3ea; color: #3b4456; font-weight: 800; box-shadow: none; }
.logo.dark { background: #1d2433; box-shadow: none; }
.who { flex: 1; min-width: 0; }
.tk { font-size: 15px; font-weight: 800; }
.nm { font-size: 12px; color: #6b7280; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.chg { font-size: 15px; font-weight: 800; padding: 5px 10px; border-radius: 8px; min-width: 86px; text-align: center; }
.chg.up { background: #dcfce7; color: #15803d; } .chg.down { background: #ffe4e6; color: #be123c; }
.last { font-size: 13px; color: #6b7280; font-weight: 600; width: 80px; text-align: right; }
.foot { margin-top: 18px; height: 26px; }
"""


def num(text):
    try:
        return float(str(text).replace("$", "").replace(",", "").replace("%", "").replace("+", ""))
    except ValueError:
        return 0.0


def etf_quote(sym):
    res = YH.chart(sym, "1d", "5m")
    m = res["meta"]
    closes = res["indicators"]["quote"][0].get("close") or []
    pts = []
    for t, c in zip(res.get("timestamp") or [], closes):
        et = datetime.fromtimestamp(t, EASTERN)
        if c is not None and (9, 30) <= (et.hour, et.minute) <= (16, 0):
            pts.append(c)
    price = m.get("regularMarketPrice") or (pts[-1] if pts else 0.0)
    prev = m.get("chartPreviousClose") or m.get("previousClose") or price
    return {"price": price, "pct": (price / prev - 1) * 100 if prev else 0.0, "prev": prev, "points": pts,
            "asof": datetime.fromtimestamp(m.get("regularMarketTime") or 0, EASTERN)}


def coin_quote(cid):
    q = json.loads(fetch(f"https://api.coingecko.com/api/v3/simple/price?ids={cid}&vs_currencies=usd&include_24hr_change=true"))[cid]
    chart = json.loads(fetch(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days=1"))["prices"]
    pts = [p[1] for p in chart]
    return {"price": q["usd"], "pct": q.get("usd_24h_change") or 0.0, "prev": pts[0] if pts else 0, "points": pts}


def movers():
    def side(order):
        quotes, _ = YH.screen(MOVER_CAP, sort_field="percentchange", sort_type=order, size=5)
        return [{"symbol": q["symbol"], "name": q.get("shortName") or q.get("longName") or q["symbol"],
                 "change": q.get("regularMarketChangePercent") or 0.0, "lastSalePrice": q.get("regularMarketPrice") or 0.0}
                for q in quotes[:5]]
    return side("DESC"), side("ASC")


def fear_greed():
    d = json.loads(fetch("https://api.alternative.me/fng/?limit=1"))["data"][0]
    return int(d["value"]), d["value_classification"]


def spark(points, prev, up):
    if len(points) < 2:
        return ""
    w, h = 330, 58
    lo, hi = min(points + [prev]), max(points + [prev])
    rng = (hi - lo) or 1
    step = w / (len(points) - 1)
    xy = [(i * step, h - 4 - (v - lo) / rng * (h - 8)) for i, v in enumerate(points)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    color = "#22c55e" if up else "#f43f5e"
    py = h - 4 - (prev - lo) / rng * (h - 8)
    gid = f"g{abs(hash(line)) % 10**8}"
    return (f'<svg class="spark" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{color}" stop-opacity=".28"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></linearGradient></defs>'
            f'<line x1="0" y1="{py:.1f}" x2="{w}" y2="{py:.1f}" stroke="#3a4356" stroke-dasharray="3 4"/>'
            f'<polygon points="0,{h} {line} {w},{h}" fill="url(#{gid})"/>'
            f'<polyline points="{line}" fill="none" stroke="{color}" stroke-width="2.2" stroke-linejoin="round"/></svg>')


def money(v):
    return f"${v:,.0f}" if v >= 1000 else f"${v:,.2f}"


def tile(label, tag, q):
    up = q["pct"] > 0.005
    cls = "up" if up else ("down" if q["pct"] < -0.005 else "flat")
    sign = "+" if q["pct"] > 0 else ""
    return (f'<div class="tile"><div class="tname">{label}<span class="tag">{tag}</span></div>'
            f'<div class="pct {cls}">{sign}{q["pct"]:.2f}%</div><div class="px">{money(q["price"])}</div>'
            f'{spark(q["points"], q["prev"], up)}</div>')


def mover_rows(rows, logos):
    out = []
    for r in rows:
        sym = html.escape(r["symbol"])
        logo = logos.get(r["symbol"])
        lg = f'<div class="logo"><img data-sym="{sym}" src="{logo}"></div>' if logo else f'<div class="logo letter">{sym[:1]}</div>'
        name = r["name"].replace(" Common Stock", "").replace(" Class A", "").replace(" Ordinary Shares", "").replace(", Inc.", "").replace(" Inc.", "")
        pct = num(r["change"])
        out.append(f'<div class="row">{lg}<div class="who"><div class="tk">{sym}</div><div class="nm">{html.escape(name)}</div></div>'
                   f'<div class="last">${num(r["lastSalePrice"]):,.2f}</div>'
                   f'<div class="chg {"up" if pct >= 0 else "down"}">{"+" if pct > 0 else ""}{pct:.2f}%</div></div>')
    return "".join(out)


def build(out_path):
    with ThreadPoolExecutor(max_workers=8) as pool:
        etf_f = {s: pool.submit(etf_quote, s) for s, _ in ETFS}
        coin_f = {c: pool.submit(coin_quote, c) for c, _, _ in COINS}
        mv_f, fg_f = pool.submit(movers), pool.submit(fear_greed)
        quotes = {s: f.result() for s, f in etf_f.items()}
        coins = {c: f.result() for c, f in coin_f.items()}
        gainers, losers = mv_f.result()
        try:
            fg = fg_f.result()
        except Exception:  # noqa: BLE001
            fg = None
        logos = dict(zip([r["symbol"] for r in gainers + losers],
                         pool.map(_logo_data, [r["symbol"] for r in gainers + losers])))

    today = datetime.now(EASTERN)
    tiles = [tile(label, sym, quotes[sym]) for sym, label in ETFS]
    tiles += [tile(label, tag, coins[cid]) for cid, tag, label in COINS]
    fg_html = ""
    if fg:
        fg_html = (f'<div class="fg"><div class="lbl"><span>Crypto Fear &amp; Greed</span><span>{fg[0]}/100</span></div>'
                   f'<div class="val">{html.escape(fg[1])}</div><div class="bar"><i style="left:calc({fg[0]}% - 2px)"></i></div></div>')
    page = f"""<!doctype html><html><head><meta charset="utf-8">{FONT_LINK}<style>{CSS}</style></head><body><div class="wrap">
<div class="head"><div><div class="kicker">Market close</div><div class="title">{today.strftime("%A, %B")} {today.day}</div></div>{fg_html}</div>
<div class="tiles">{"".join(tiles)}</div>
<div class="movers"><div class="mv"><div class="mvh g">▲ Top gainers · US stocks $10B+</div>{mover_rows(gainers, logos)}</div>
<div class="mv"><div class="mvh l">▼ Top losers · US stocks $10B+</div>{mover_rows(losers, logos)}</div></div>
<div class="foot"><span>Stocks via their big ETFs (SPY, QQQ, DIA, IWM, GLD, USO) · crypto is 24h</span><span>Data: Yahoo Finance, CoinGecko · Not financial advice</span></div>
</div><script>{LOGO_FIX_JS}</script></body></html>"""
    height = 34 + 84 + 22 + 2 * 178 + 12 + 12 + 300 + 18 + 26 + 34
    ok = html_to_png(page, WIDTH, height, out_path)
    spy = quotes["SPY"]
    summary = (f"📊 **Market close · {today:%a %b} {today.day}** — S&P {'+' if spy['pct'] > 0 else ''}{spy['pct']:.2f}% · "
               f"Nasdaq {'+' if quotes['QQQ']['pct'] > 0 else ''}{quotes['QQQ']['pct']:.2f}% · "
               f"BTC {'+' if coins['bitcoin']['pct'] > 0 else ''}{coins['bitcoin']['pct']:.2f}%")
    return ok, summary, spy["asof"]


def traded_today(asof):
    """True if SPY's last trade is from today (skips weekends and market holidays)."""
    return asof.date() == datetime.now(EASTERN).date()


TRY_LATER = 75  # run_all.py: not posted yet, but not an error


def main():
    dry_run = "--dry-run" in sys.argv
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook and not dry_run:
        sys.exit("Missing DISCORD_WEBHOOK_URL. Add it as a GitHub secret.")
    out = os.path.join(HERE, "recap_preview.png")
    try:
        ok, summary, asof = build(out)
    except Exception as e:  # noqa: BLE001  data source slow or down: try again next run
        print(f"Recap: market data unavailable ({e}); will retry next run.")
        sys.exit(TRY_LATER)
    if dry_run:
        print(f"Image: {out if ok else 'FAILED'}\n{summary}\nasof: {asof} traded_today={traded_today(asof)}")
        return
    if not traded_today(asof) and "--force" not in sys.argv:
        print("Market didn't trade today; no recap.")
        return
    if ok:
        with open(out, "rb") as f:
            post_discord_file(webhook, {"username": BOT_NAME, "content": summary}, "market-recap.png", f.read())
    else:
        post_discord(webhook, {"username": BOT_NAME, "content": summary})
    print("Posted market recap.")


if __name__ == "__main__":
    main()
