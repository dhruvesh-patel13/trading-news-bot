"""Draws the weekly earnings board as a PNG (HTML + headless Chrome).

Layout: Monday to Friday across, each day split into Before Open and After Close,
each company shown as logo + name + ticker, biggest companies first.

render_board(days, week_label, subtitle, out_path, short_name) -> True if the PNG was made.
`days` is a list of (date, before_open_rows, after_close_rows, extra_count).
"""
import base64
import html
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from bot_utils import fetch

WIDTH = 1800
# Fixed sizes (px) shared by the CSS and the height math below.
PAD, HEAD_H, GAP, DAYHEAD_H, CARD_PAD, ROW_H, MORE_H, FOOT_H = 34, 84, 18, 66, 8, 64, 30, 26

SUN = ('<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.4" '
       'stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
       'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>')
MOON = '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>'

CSS = f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ width: {WIDTH}px; background: #0b1020; color: #eef1f6;
  font-family: Inter, "Helvetica Neue", Arial, "Liberation Sans", "DejaVu Sans", sans-serif; -webkit-font-smoothing: antialiased; }}
.wrap {{ padding: {PAD}px; background:
  radial-gradient(1000px 320px at 0% 0%, rgba(124,92,255,.22), transparent 70%),
  radial-gradient(800px 280px at 100% 0%, rgba(56,189,248,.14), transparent 70%); }}
.head {{ height: {HEAD_H}px; display: flex; justify-content: space-between; align-items: flex-end; }}
.kicker {{ font-size: 14px; font-weight: 700; letter-spacing: .18em; text-transform: uppercase; color: #a78bfa; }}
.title {{ font-size: 40px; font-weight: 800; letter-spacing: -.02em; margin-top: 4px; }}
.sub {{ text-align: right; font-size: 14px; color: #9aa3b5; font-weight: 500; line-height: 1.55; }}
.sub b {{ color: #eef1f6; font-weight: 700; }}
.board {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin-top: {GAP}px; }}
.dayhead {{ height: {DAYHEAD_H}px; }}
.dname {{ text-align: center; font-size: 20px; font-weight: 800; }}
.dname span {{ font-size: 14px; font-weight: 600; color: #8a93a6; margin-left: 6px; }}
.sessions {{ display: grid; grid-template-columns: 1fr 1fr; margin-top: 10px; }}
.sess {{ display: flex; align-items: center; justify-content: center; gap: 6px; font-size: 12px; font-weight: 700;
  letter-spacing: .08em; text-transform: uppercase; }}
.bmo {{ color: #fbbf24; }} .amc {{ color: #a5b4fc; }}
.card {{ background: #f6f7f9; border-radius: 14px; padding: {CARD_PAD}px 0; display: flex; flex-direction: column;
  position: relative; }}
.cols {{ display: grid; grid-template-columns: 1fr 1fr; flex: 1; align-items: start; }}
.card:before {{ content: ""; position: absolute; left: 50%; top: 12px; bottom: {MORE_H + 12}px; width: 1px; background: #e1e4ea; }}
.col {{ padding: 0 8px; }}
.cell {{ height: {ROW_H}px; display: flex; align-items: center; gap: 9px; padding: 0 4px; }}
.logo {{ width: 40px; height: 40px; border-radius: 10px; background: #fff; flex: none; display: flex; align-items: center;
  justify-content: center; overflow: hidden; box-shadow: inset 0 0 0 1px #e3e6ec; }}
.logo img {{ width: 32px; height: 32px; object-fit: contain; }}
.logo.letter {{ background: #dfe3ea; color: #3b4456; font-weight: 800; font-size: 16px; box-shadow: none; }}
.logo.dark {{ background: #1d2433; box-shadow: none; }}
.txt {{ min-width: 0; flex: 1; }}
.nm {{ font-size: 13.5px; font-weight: 800; color: #111827; line-height: 1.15; letter-spacing: -.01em;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
.tk {{ font-size: 11px; font-weight: 700; color: #6b7280; margin-top: 3px; letter-spacing: .04em; }}
.tba {{ color: #b45309; font-weight: 700; }}
.none {{ height: {ROW_H}px; display: flex; align-items: center; justify-content: center; color: #b3b9c5; font-size: 20px; }}
.more {{ height: {MORE_H}px; flex: none; display: flex; align-items: center; justify-content: center;
  font-size: 12px; font-weight: 600; color: #8a93a6; }}
.foot {{ height: {FOOT_H}px; margin-top: {GAP}px; display: flex; justify-content: space-between; align-items: flex-end;
  font-size: 13px; color: #6f788b; font-weight: 500; }}
"""

# White logos with see-through backgrounds vanish on a white tile, so give those a dark tile.
LOGO_FIX_JS = """
document.querySelectorAll('.logo img').forEach(function (img) {
  function check() {
    try {
      var c = document.createElement('canvas'), s = 32; c.width = c.height = s;
      var x = c.getContext('2d'); x.drawImage(img, 0, 0, s, s);
      var d = x.getImageData(0, 0, s, s).data, sum = 0, n = 0, lo = 255, hi = 0;
      for (var j = 0; j < d.length; j += 4) {
        if (d[j + 3] > 60) { var l = 0.299 * d[j] + 0.587 * d[j + 1] + 0.114 * d[j + 2]; lo = Math.min(lo, l); hi = Math.max(hi, l); }
      }
      var solid = d[3] > 200 && d[(s * s - 1) * 4 + 3] > 200;
      if (solid && hi - lo < 12 && hi > 230) {  // blank white square: show the first letter instead
        var tile = img.parentElement; tile.classList.add('letter'); tile.textContent = img.dataset.sym.charAt(0); return;
      }
      if (d[3] > 200 && d[(s * s - 1) * 4 + 3] > 200) return;  // solid background: keep white tile
      for (var i = 0; i < d.length; i += 4) {
        if (d[i + 3] > 60) { sum += 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; n++; }
      }
      if (!n || sum / n > 200) img.parentElement.classList.add('dark');
    } catch (e) {}
  }
  if (img.complete) check(); else img.onload = check;
});
"""


def _logo_data(symbol):
    try:
        raw = fetch(f"https://financialmodelingprep.com/image-stock/{symbol}.png", timeout=8, tries=1)
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return "data:image/png;base64," + base64.b64encode(raw).decode()
    except Exception:  # noqa: BLE001
        pass
    return None


def _cells(rows, logos, short_name):
    if not rows:
        return '<div class="none">—</div>'
    out = []
    for r in rows:
        sym = html.escape(r["symbol"])
        logo = logos.get(r["symbol"])
        logo_html = (f'<div class="logo"><img data-sym="{sym}" src="{logo}"></div>' if logo
                     else f'<div class="logo letter">{sym[:1]}</div>')
        tba = ' · <span class="tba">TBA</span>' if r.get("tba") else ""
        out.append(f'<div class="cell">{logo_html}<div class="txt"><div class="nm">{html.escape(short_name(r.get("name")))}</div>'
                   f'<div class="tk">{sym}{tba}</div></div></div>')
    return "".join(out)


def render_board(days, week_label, subtitle, out_path, short_name):
    chrome = _find_chrome()
    if not chrome:
        print("! Chrome not found, can't draw the image.")
        return False

    symbols = sorted({r["symbol"] for _, bmo, amc, _ in days for r in bmo + amc})
    with ThreadPoolExecutor(max_workers=10) as pool:
        logos = dict(zip(symbols, pool.map(_logo_data, symbols)))

    rows = max([max(len(bmo), len(amc), 1) for _, bmo, amc, _ in days] or [1])
    any_more = any(extra > 0 for *_, extra in days)
    heads, cards = [], []
    for day, bmo, amc, extra in days:
        heads.append(f'<div class="dayhead"><div class="dname">{day.strftime("%A")}<span>{day.strftime("%b")} {day.day}</span></div>'
                     f'<div class="sessions"><div class="sess bmo">{SUN}Before open</div>'
                     f'<div class="sess amc">{MOON}After close</div></div></div>')
        more = f'<div class="more">+{extra} more reporting</div>' if extra > 0 else ('<div class="more"></div>' if any_more else "")
        cards.append(f'<div class="card"><div class="cols"><div class="col">{_cells(bmo, logos, short_name)}</div>'
                     f'<div class="col">{_cells(amc, logos, short_name)}</div></div>{more}</div>')

    page = f"""<!doctype html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=block" rel="stylesheet">
<style>{CSS}</style></head><body><div class="wrap">
<div class="head"><div><div class="kicker">Earnings this week</div><div class="title">{html.escape(week_label)}</div></div>
<div class="sub">{subtitle}</div></div>
<div class="board">{"".join(heads)}{"".join(cards)}</div>
<div class="foot"><span>Biggest companies first · Times are US Eastern</span><span>Data: Yahoo Finance · Not financial advice</span></div>
</div><script>{LOGO_FIX_JS}</script></body></html>"""

    card_h = CARD_PAD * 2 + rows * ROW_H + (MORE_H if any_more else 0)
    height = PAD + HEAD_H + GAP + DAYHEAD_H + card_h + GAP + FOOT_H + PAD + 4
    with tempfile.TemporaryDirectory() as tmp:
        page_path = os.path.join(tmp, "board.html")
        with open(page_path, "w") as f:
            f.write(page)
        cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               "--force-device-scale-factor=2", f"--window-size={WIDTH},{height}",
               "--virtual-time-budget=8000", f"--screenshot={os.path.abspath(out_path)}", f"file://{page_path}"]
        if os.environ.get("CI"):
            cmd.insert(1, "--no-sandbox")
        try:
            subprocess.run(cmd, check=True, timeout=90, capture_output=True)
        except (subprocess.SubprocessError, OSError) as e:
            print(f"! Chrome failed to draw the image: {e}")
            return False
    return os.path.exists(out_path) and os.path.getsize(out_path) > 10_000


def _find_chrome():
    for p in (os.environ.get("CHROME_PATH"),
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"),
              shutil.which("chromium"), shutil.which("chromium-browser")):
        if p and os.path.exists(p):
            return p
    return None
