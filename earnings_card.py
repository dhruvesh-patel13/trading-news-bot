"""Draws the weekly earnings calendar as a clean PNG (HTML + headless Chrome).

render_card(days, span_text, out_path) -> True if the PNG was made.
`days` is a list of (date, rows) where rows are Nasdaq rows already filtered to big names.
"""
import base64
import html
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from bot_utils import fetch

WIDTH = 1200
# Fixed sizes (px) shared by the CSS and the height math below.
PAD, HEAD_H, GAP, FOOT_H = 36, 96, 22, 34
DAY_H, LABEL_H, ROW_H, SECTION_GAP, MORE_H, EMPTY_H = 58, 30, 50, 10, 26, 64

SECTIONS = [
    ("time-pre-market", "Before open", "bmo"),
    ("time-after-hours", "After close", "amc"),
    ("", "Time TBA", "tba"),
]

SUN = ('<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.4" '
       'stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
       'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>')
MOON = ('<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>')
CLOCK = ('<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.4" '
         'stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>')
ICONS = {"bmo": SUN, "amc": MOON, "tba": CLOCK}

CSS = f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ width: {WIDTH}px; background: #0c0e13; color: #e9ecf1;
  font-family: Inter, "Helvetica Neue", Arial, "Liberation Sans", "DejaVu Sans", sans-serif;
  -webkit-font-smoothing: antialiased; }}
.wrap {{ padding: {PAD}px; background:
  radial-gradient(900px 300px at 0% 0%, rgba(124,92,255,.16), transparent 70%),
  radial-gradient(700px 260px at 100% 0%, rgba(56,189,248,.10), transparent 70%); }}
.head {{ height: {HEAD_H}px; display: flex; justify-content: space-between; align-items: flex-end;
  border-bottom: 1px solid #222734; padding-bottom: 18px; }}
.kicker {{ font-size: 13px; font-weight: 700; letter-spacing: .16em; text-transform: uppercase; color: #a78bfa; }}
.title {{ font-size: 38px; font-weight: 800; letter-spacing: -.02em; margin-top: 6px; }}
.legend {{ display: flex; gap: 10px; font-size: 13px; font-weight: 600; color: #aab2c0; }}
.pill {{ display: inline-flex; align-items: center; gap: 6px; padding: 6px 11px; border-radius: 999px;
  background: #151923; border: 1px solid #242a37; }}
.bmo {{ color: #fbbf24; }} .amc {{ color: #818cf8; }} .tba {{ color: #94a3b8; }}
.grid {{ display: grid; grid-template-columns: repeat(var(--cols), 1fr); gap: 12px; margin-top: {GAP}px; align-items: start; }}
.day {{ background: #12151d; border: 1px solid #1f2430; border-radius: 16px; padding: 0 10px 10px; }}
.dayhead {{ height: {DAY_H}px; display: flex; align-items: baseline; justify-content: space-between;
  padding: 18px 4px 0; }}
.dname {{ font-size: 18px; font-weight: 800; }}
.ddate {{ font-size: 13px; font-weight: 600; color: #7d8696; }}
.label {{ height: {LABEL_H}px; display: flex; align-items: center; gap: 6px; padding: 0 4px;
  font-size: 11px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; }}
.section {{ margin-bottom: {SECTION_GAP}px; }}
.row {{ height: {ROW_H}px; display: flex; align-items: center; gap: 10px; padding: 0 8px; border-radius: 10px; }}
.row:nth-child(even) {{ background: #161a24; }}
.logo {{ width: 32px; height: 32px; border-radius: 9px; background: #fff; flex: none; display: flex;
  align-items: center; justify-content: center; overflow: hidden; }}
.logo img {{ width: 26px; height: 26px; object-fit: contain; }}
.logo.letter {{ background: #2a3142; color: #cbd2de; font-weight: 800; font-size: 14px; }}
.logo.dark {{ background: #232a3a; box-shadow: inset 0 0 0 1px #343c4f; }}
.who {{ flex: 1; min-width: 0; }}
.tk {{ font-size: 15px; font-weight: 800; letter-spacing: .01em; }}
.nm {{ font-size: 11px; color: #7d8696; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 1px; }}
.num {{ text-align: right; flex: none; }}
.cap {{ font-size: 12px; font-weight: 700; color: #cbd2de; }}
.eps {{ font-size: 10.5px; color: #7d8696; margin-top: 2px; }}
.more {{ height: {MORE_H}px; display: flex; align-items: center; padding: 0 8px; font-size: 11.5px; color: #6b7384; font-weight: 600; }}
.empty {{ height: {EMPTY_H}px; display: flex; align-items: center; justify-content: center; font-size: 13px;
  color: #5f6777; border: 1px dashed #262c39; border-radius: 10px; }}
.foot {{ height: {FOOT_H}px; margin-top: {GAP}px; display: flex; justify-content: space-between; align-items: flex-end;
  font-size: 12px; color: #5f6777; font-weight: 500; }}
"""


# White logos with see-through backgrounds vanish on a white tile, so give those a dark tile.
LOGO_FIX_JS = """
document.querySelectorAll('.logo img').forEach(function (img) {
  function check() {
    try {
      var c = document.createElement('canvas'), s = 32; c.width = c.height = s;
      var x = c.getContext('2d'); x.drawImage(img, 0, 0, s, s);
      var d = x.getImageData(0, 0, s, s).data, sum = 0, n = 0;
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


def _cap(v):
    return f"${v / 1e12:.1f}T" if v >= 1e12 else f"${v / 1e9:.0f}B"


def _eps(text):
    t = (text or "").strip()
    if not t or t.upper() == "N/A":
        return ""
    if t.startswith("(") and t.endswith(")"):
        t = "-" + t[1:-1]
    return "EPS est " + t.replace("$", "")


def _section_key(row):
    t = row.get("time") or ""
    return t if t in ("time-pre-market", "time-after-hours") else ""


def render_card(days, span_text, out_path, short_name, extra_counts, min_cap_label="$10B+"):
    """days: list of (date, rows). extra_counts: list of ints (smaller companies not shown)."""
    chrome = _find_chrome()
    if not chrome:
        print("! Chrome not found, can't draw the image.")
        return False

    symbols = sorted({r["symbol"] for _, rows in days for r in rows})
    with ThreadPoolExecutor(max_workers=8) as pool:
        logos = dict(zip(symbols, pool.map(_logo_data, symbols)))

    cols, col_heights = [], []
    for (day, rows), extra in zip(days, extra_counts):
        h = DAY_H
        parts = [f'<div class="dayhead"><span class="dname">{day.strftime("%A")}</span>'
                 f'<span class="ddate">{day.strftime("%b")} {day.day}</span></div>']
        if not rows:
            parts.append('<div class="empty">No big reports</div>')
            h += EMPTY_H
        for key, label, cls in SECTIONS:
            group = [r for r in rows if _section_key(r) == key]
            if not group:
                continue
            items = []
            for r in group:
                sym = html.escape(r["symbol"])
                logo = logos.get(r["symbol"])
                logo_html = (f'<div class="logo"><img src="{logo}"></div>' if logo
                             else f'<div class="logo letter">{sym[:1]}</div>')
                eps = _eps(r.get("epsForecast"))
                items.append(
                    f'<div class="row">{logo_html}<div class="who"><div class="tk">{sym}</div>'
                    f'<div class="nm">{html.escape(short_name(r.get("name")))}</div></div>'
                    f'<div class="num"><div class="cap">{_cap(r["cap"])}</div>'
                    f'<div class="eps">{eps}</div></div></div>')
            parts.append(f'<div class="section"><div class="label {cls}">{ICONS[cls]}{label}</div>{"".join(items)}</div>')
            h += LABEL_H + len(group) * ROW_H + SECTION_GAP
        if extra > 0:
            parts.append(f'<div class="more">+{extra} smaller companies</div>')
            h += MORE_H
        h += 10 + 2  # bottom padding + border
        cols.append(f'<div class="day">{"".join(parts)}</div>')
        col_heights.append(h)

    page = f"""<!doctype html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=block" rel="stylesheet">
<style>{CSS}</style></head><body><div class="wrap">
<div class="head"><div><div class="kicker">Earnings this week</div><div class="title">{html.escape(span_text)}</div></div>
<div class="legend"><span class="pill bmo">{SUN}Before open</span><span class="pill amc">{MOON}After close</span>
<span class="pill">{min_cap_label} companies</span></div></div>
<div class="grid" style="--cols:{max(len(cols), 1)}">{"".join(cols)}</div>
<div class="foot"><span>Times are US Eastern · EPS est = expected profit per share</span><span>Data: Nasdaq · Not financial advice</span></div>
</div><script>{LOGO_FIX_JS}</script></body></html>"""

    height = PAD + HEAD_H + GAP + max(col_heights or [EMPTY_H]) + GAP + FOOT_H + PAD + 4
    with tempfile.TemporaryDirectory() as tmp:
        page_path = os.path.join(tmp, "card.html")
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
