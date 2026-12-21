"""Yahoo Finance data for the bots (Python standard library only). Replaces Nasdaq's API, which started
blocking scripted requests around 2026-12-17.

Yahoo answers a plain bot user agent but returns 429 to fake browser agents, so keep YAHOO_UA as it is.
Quotes and the screener need a cookie + "crumb" (no account): fc.yahoo.com sets the cookie, /v1/test/getcrumb gives the crumb.
"""
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

YAHOO_UA = "Mozilla/5.0 (compatible; trading-news-bot)"
HOSTS = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
ET = ZoneInfo("America/New_York")
EXCHANGES = ("NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS")  # Nasdaq, NYSE, NYSE American, Arca, Cboe (no OTC)
HERE = os.path.dirname(os.path.abspath(__file__))
CALENDAR = os.path.join(HERE, "calendar.json")


class Yahoo:
    def __init__(self, pause=0.3):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.crumb, self.pause, self._last = None, pause, 0.0

    def _open(self, url, body=None, timeout=20):
        wait = self.pause - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()
        headers = {"User-Agent": YAHOO_UA, "Accept": "*/*"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers)
        with self.op.open(req, timeout=timeout) as r:
            return r.read()

    def _get_crumb(self):
        if self.crumb:
            return self.crumb
        try:
            self._open("https://fc.yahoo.com", timeout=10)
        except Exception:  # noqa: BLE001  answers 404 but still sets the cookie
            pass
        last = None
        for host in HOSTS:
            try:
                c = self._open(host + "/v1/test/getcrumb").decode().strip()
                if c and "<" not in c and len(c) < 40:
                    self.crumb = c
                    return c
            except Exception as e:  # noqa: BLE001
                last = e
        raise RuntimeError(f"no Yahoo crumb ({last})")

    def get(self, path, crumb=False, body=None):
        if crumb:
            path += ("&" if "?" in path else "?") + "crumb=" + urllib.parse.quote(self._get_crumb())
        data = json.dumps(body).encode() if body is not None else None
        last = None
        for attempt in range(2):
            for host in HOSTS:
                try:
                    return json.loads(self._open(host + path, data))
                except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
                    last = e
            time.sleep(4 * (attempt + 1))
        raise RuntimeError(f"Yahoo {path.split('?')[0]}: {last}")

    def quotes(self, symbols):
        out = {}
        symbols = list(symbols)
        for i in range(0, len(symbols), 50):
            res = self.get("/v7/finance/quote?symbols=" + ",".join(symbols[i:i + 50]), crumb=True)
            for q in res["quoteResponse"]["result"]:
                out[q["symbol"]] = q
        return out

    def chart(self, sym, rng="1d", interval="5m"):
        return self.get(f"/v8/finance/chart/{urllib.parse.quote(sym)}?range={rng}&interval={interval}")["chart"]["result"][0]

    def screen(self, min_cap, sort_field="intradaymarketcap", sort_type="DESC", size=250, offset=0):
        query = {"operator": "AND", "operands": [
            {"operator": "EQ", "operands": ["region", "us"]},
            {"operator": "GT", "operands": ["intradaymarketcap", min_cap]},
            {"operator": "OR", "operands": [{"operator": "EQ", "operands": ["exchange", x]} for x in EXCHANGES]}]}
        body = {"offset": offset, "size": size, "sortField": sort_field, "sortType": sort_type,
                "quoteType": "EQUITY", "query": query}
        res = self.get("/v1/finance/screener", crumb=True, body=body)["finance"]["result"][0]
        return res.get("quotes") or [], res.get("total") or 0

    def earnings_history(self, sym):
        res = self.get(f"/v10/finance/quoteSummary/{urllib.parse.quote(sym)}?modules=earningsHistory", crumb=True)
        return res["quoteSummary"]["result"][0].get("earningsHistory", {}).get("history", [])


def _session(ts):
    t = datetime.fromtimestamp(ts, ET)
    if t.hour == 0 and t.minute == 0:
        return t.date(), ""  # date only
    return t.date(), "time-pre-market" if t.hour < 12 else "time-after-hours" if t.hour >= 15 else ""


def week_calendar(yh, days, min_cap=1e9):
    """Reports in `days` (dates) from US-listed stocks worth min_cap+, Nasdaq-calendar-shaped rows:
    {symbol, name, time, cap, date}. Yahoo's screener can't filter by report date, so page through by size."""
    want, rows, seen = set(days), [], set()
    offset = 0
    while offset < 6000:
        quotes, total = yh.screen(min_cap, offset=offset)
        for q in quotes:
            sym = q.get("symbol")
            if not sym or sym in seen:
                continue
            seen.add(sym)
            for key in ("earningsTimestamp", "earningsTimestampStart"):
                ts = q.get(key)
                if not ts:
                    continue
                d, tm = _session(ts)
                if d in want:
                    rows.append({"symbol": sym, "name": q.get("longName") or q.get("shortName") or sym, "time": tm,
                                 "cap": float(q.get("marketCap") or 0), "date": d.isoformat(),
                                 "estimate": q.get("isEarningsDateEstimate", False)})
                    break
        offset += len(quotes)
        if not quotes or offset >= total:
            break
    rows.sort(key=lambda r: r["cap"], reverse=True)
    return rows


def week_of(day):
    """Mon..Fri of the trading week for `day` (Sat/Sun -> next week)."""
    monday = day + timedelta(days=7 - day.weekday()) if day.weekday() >= 5 else day - timedelta(days=day.weekday())
    return [monday + timedelta(days=i) for i in range(5)]


def cached_calendar(yh, day, max_age_hours=20):
    """This week's calendar, rebuilt at most every `max_age_hours` (dates move, so it is refreshed daily)."""
    days = week_of(day)
    try:
        with open(CALENDAR) as f:
            c = json.load(f)
        age = time.time() - c.get("built", 0)
        if c.get("week") == days[0].isoformat() and age < max_age_hours * 3600:
            return c["rows"]
    except (FileNotFoundError, ValueError, KeyError):
        pass
    rows = week_calendar(yh, days)
    with open(CALENDAR, "w") as f:
        json.dump({"week": days[0].isoformat(), "built": int(time.time()), "rows": rows}, f, indent=0)
    return rows


def eps_surprise(yh, sym, today):
    """EPS surprise % for a report posted in the last ~2.5 months, else None (not out yet)."""
    hist = [h for h in yh.earnings_history(sym) if (h.get("quarter") or {}).get("raw")]
    if not hist:
        return None
    h = max(hist, key=lambda h: h["quarter"]["raw"])
    q_end = date.fromtimestamp(h["quarter"]["raw"])
    if (today - q_end).days > 75:
        return None
    act, est = (h.get("epsActual") or {}).get("raw"), (h.get("epsEstimate") or {}).get("raw")
    sp = (h.get("surprisePercent") or {}).get("raw")
    if sp is not None:
        return round(sp * 100, 2)
    if act is not None and est:
        return round((act - est) / abs(est) * 100, 2)
    return None
