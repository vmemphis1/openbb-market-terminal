"""Local market terminal on top of OpenBB. Run: python server.py (see README.md)"""

import hashlib
import json
import math
import os
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote as quote_url
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import certifi

HERE = Path(__file__).resolve().parent


def server_version(root):
    # Capture inputs before importing local modules. Never send this digest to clients.
    digest = hashlib.sha256()
    for path in sorted(root.glob("*.py")) + [root / "keys.env", root / "requirements.txt"]:
        if not path.name.startswith("test_") and path.is_file():
            digest.update(path.name.encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.digest()


START_VERSION = server_version(HERE)

# python.org builds of Python ship without a CA bundle wired up.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

import uvicorn
from curl_cffi import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from bars import (DAY, INTERVALS, binance_candles, binance_pair, clean, four_hours, local_day, midnight,
                  offset, window_end)
from live import KEYS, MACRO, redact, stream, transform
from oil import oil_inventories
import exposure
import funds
import journal
from portfolio import (CURRENCY_RE, SYMBOL_RE, Book, BookError, clean_event, clean_lot, parse_csv,
                       parse_day, to_csv)
from sectors import FUNDS, sector_map
from watchlist import Watchlist

PORT = int(os.environ.get("PORT", "8700"))

# Edit these lists to change what is on screen: (Yahoo symbol, label).
GROUPS = {
    "indices": [("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^DJI", "Dow"), ("^RUT", "Russell 2000"),
                ("^VIX", "VIX"), ("^AXJO", "ASX 200"), ("^N225", "Nikkei"), ("^HSI", "Hang Seng"),
                ("^FTSE", "FTSE 100"), ("^GDAXI", "DAX"), ("^STOXX50E", "Euro Stoxx 50")],
    "fx": [("EURUSD=X", "EUR/USD"), ("GBPUSD=X", "GBP/USD"), ("AUDUSD=X", "AUD/USD"),
           ("USDJPY=X", "USD/JPY"), ("USDCNY=X", "USD/CNY"), ("DX-Y.NYB", "Dollar Index")],
    "commodities": [("GC=F", "Gold"), ("SI=F", "Silver"), ("HG=F", "Copper"), ("CL=F", "WTI Crude"),
                    ("BZ=F", "Brent"), ("NG=F", "Nat Gas")],
    "crypto": [("BTC-USD", "Bitcoin"), ("ETH-USD", "Ethereum"), ("SOL-USD", "Solana"), ("XRP-USD", "XRP")],
    "sectors": FUNDS,
    "stocks": [(s, s) for s in (
        "AAPL MSFT NVDA AMZN GOOGL META TSLA AVGO AMD NFLX JPM BAC V MA UNH LLY XOM CVX WMT COST "
        "HD PG KO DIS CRM ORCL INTC QCOM BA CAT").split()],
}
# Crypto and FX on the Finnhub live stream: board symbol -> Finnhub symbol.
# Coinbase quotes in real USD; OANDA streams FX around the clock on weekdays.
# USD/CNY and the Dollar Index have no free stream and stay on 30 s Yahoo polling.
LIVE_24H = {
    "BTC-USD": "COINBASE:BTC-USD", "ETH-USD": "COINBASE:ETH-USD",
    "SOL-USD": "COINBASE:SOL-USD", "XRP-USD": "COINBASE:XRP-USD",
    "EURUSD=X": "OANDA:EUR_USD", "GBPUSD=X": "OANDA:GBP_USD",
    "AUDUSD=X": "OANDA:AUD_USD", "USDJPY=X": "OANDA:USD_JPY",
}
NEWS_SYMBOLS =["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "GC=F", "CL=F", "BTC-USD"]

QUOTE_EVERY, NEWS_EVERY, CURVE_EVERY, EARNINGS_EVERY = 30, 180, 3600, 3600

state = {"quotes": {}, "news": [], "curve": {}, "earnings": [], "macro": [], "oil": [], "gas": [], "updated": {}, "errors": {}}
lock = threading.Lock()
pool = ThreadPoolExecutor(max_workers=10)
detail_pool = ThreadPoolExecutor(max_workers=4)
local = threading.local()


_obb = None
_obb_lock = threading.Lock()


def get_obb():
    # Only provider workers wait for OpenBB. Quotes, charts and HTTP start immediately.
    global _obb
    with _obb_lock:
        if _obb is None:
            from openbb import obb

            if KEYS.get("FRED_API_KEY"):
                obb.user.credentials.fred_api_key = KEYS["FRED_API_KEY"]
            _obb = obb
        return _obb


def num(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def session():
    if not hasattr(local, "session"):
        local.session = requests.Session(impersonate="chrome")
    return local.session


def yahoo(symbol, **params):
    """(meta, rows) straight from Yahoo's chart endpoint, each row (unix time, open,
    high, low, close, volume) with None where Yahoo has no value. params are Yahoo's:
    interval plus either range or period1 and period2 (unix seconds).

    OpenBB's yfinance provider makes several requests per call and does not run
    them in parallel, which is too slow for a live board. Everything else here
    goes through OpenBB.
    """
    response = session().get(
        f"https://query2.finance.yahoo.com/v8/finance/chart/{quote_url(symbol, safe='')}",
        params=params, timeout=15,
    )
    try:
        body = response.json()
    except ValueError:
        response.raise_for_status()
        raise
    error = (body.get("chart") or {}).get("error")
    if error:  # for example a symbol Yahoo doesn't know, or intraday data it no longer keeps
        raise LookupError(error.get("description") or error.get("code") or "Yahoo error")
    response.raise_for_status()
    result = body["chart"]["result"][0]
    values = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    columns = [values.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
    rows = [(stamp, *(num(col[i]) if i < len(col) else None for col in columns))
            for i, stamp in enumerate(result.get("timestamp") or [])]
    return result["meta"], rows


def chart(symbol, **params):
    """(meta, price bars) from Yahoo, each bar's time as exchange-local text."""
    meta, rows = yahoo(symbol, **params)
    offset = meta.get("gmtoffset", 0)
    bars = []
    for stamp, o, h, l, c, v in rows:
        if None in (o, h, l, c):
            continue
        when = datetime.fromtimestamp(stamp + offset, timezone.utc).strftime("%Y-%m-%d %H:%M")
        bars.append({"t": when, "o": o, "h": h, "l": l, "c": c, "v": v or 0})
    if not bars:
        raise ValueError("no bars")
    return meta, bars


def history(symbol, interval, span):
    return chart(symbol, interval=interval, range=span)[1]


def quote(symbol):
    meta, bars = chart(symbol, interval="1d", range="2mo")
    # One close per date: Yahoo sometimes repeats today as an extra live bar.
    days = {bar["t"][:10]: bar for bar in bars}
    closes = [bar["c"] for bar in days.values()]
    last, prev, bar = closes[-1], closes[-2], list(days.values())[-1]
    return {
        "last": last, "chg": last - prev, "pct": (last / prev - 1) * 100,
        "high": bar["h"], "low": bar["l"], "volume": bar["v"],
        "date": bar["t"][:10], "spark": closes[-22:], "at": time.time(),
        "instrument": meta.get("instrumentType"),
        "currency": meta.get("currency") or "", "name": meta.get("longName") or meta.get("shortName") or "",
    }


def refresh_quotes():
    symbols = [s for group in GROUPS.values() for s, _ in group]

    def one(symbol):
        try:
            result = quote(symbol)
        except Exception as exc:  # keep the previous value; it shows as stale
            return symbol, f"{type(exc).__name__}"
        with lock:
            state["quotes"][symbol] = result
        return symbol, None

    failed = [s for s, err in pool.map(one, symbols) if err]
    if len(failed) == len(symbols):
        raise RuntimeError("every quote failed (offline or rate limited)")
    with lock:
        state["errors"]["quotes_partial"] = ", ".join(failed) if failed else None


def company_news(symbol, limit=8):
    df = get_obb().news.company(symbol=symbol, limit=limit, provider="yfinance").to_df()
    items = []
    for when, row in df.iterrows():
        url = str(row.get("url") or "")
        items.append({
            "time": when.isoformat(), "title": str(row.get("title") or ""), "symbol": symbol,
            "source": str(row.get("source") or ""),
            "url": url if url.startswith(("https://", "http://")) else "",
        })
    return items


def refresh_news():
    def safe(symbol):
        try:
            return company_news(symbol)
        except Exception:
            return []

    seen = {}
    for items in detail_pool.map(safe, NEWS_SYMBOLS):
        for item in items:
            seen.setdefault(item["title"], item)
    if not seen:
        raise RuntimeError("no news returned")
    with lock:
        state["news"] = sorted(seen.values(), key=lambda i: i["time"], reverse=True)[:60]


def refresh_curve():
    df = get_obb().fixedincome.government.treasury_rates(
        start_date=date.today() - timedelta(days=60), provider="federal_reserve"
    ).to_df()
    tenors = [("month_1", "1M"), ("month_3", "3M"), ("month_6", "6M"), ("year_1", "1Y"), ("year_2", "2Y"),
              ("year_3", "3Y"), ("year_5", "5Y"), ("year_7", "7Y"), ("year_10", "10Y"),
              ("year_20", "20Y"), ("year_30", "30Y")]
    now, before = df.iloc[-1], df.iloc[-min(22, len(df))]
    with lock:
        state["curve"] = {
            "date": str(df.index[-1])[:10], "prior_date": str(df.index[-min(22, len(df))])[:10],
            "points": [{"tenor": label, "now": num(now[col]) * 100, "prior": num(before[col]) * 100}
                       for col, label in tenors if num(now.get(col)) is not None],
        }


def text(value):
    """A provider field as a string, with missing values as empty."""
    value = "" if value is None else str(value)
    return "" if value.lower() in ("nan", "nat", "none", "<na>") else value


NASDAQ_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def nasdaq_num(value):
    s = text(value).strip().replace("$", "").replace(",", "").replace("(", "-").replace(")", "")
    return num(s)


def refresh_earnings():
    # OpenBB's Nasdaq provider hardcodes a 5s timeout, which api.nasdaq.com often exceeds.
    days = [d.isoformat() for i in range(11) if (d := date.today() + timedelta(days=i)).weekday() < 5]

    def one(day):
        try:
            with requests.Session(impersonate="chrome") as session:
                response = session.get(
                    "https://api.nasdaq.com/api/calendar/earnings",
                    params={"date": day}, headers=NASDAQ_HEADERS, timeout=25,
                )
            response.raise_for_status()
            body = response.json()
            if (body.get("status") or {}).get("rCode") != 200:
                return day, None
            return day, ((body.get("data") or {}).get("rows")) or []
        except Exception:
            return day, None

    rows, ok = [], 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        for day, items in ex.map(one, days):
            if items is None:
                continue
            ok += 1
            for r in items:
                cap = nasdaq_num(r.get("marketCap"))
                # Only companies above US$2B, so the list stays readable.
                if cap and cap >= 2e9:
                    rows.append({
                        "date": day, "symbol": text(r.get("symbol")).strip(), "name": text(r.get("name")).strip(),
                        "eps": nasdaq_num(r.get("epsForecast")), "prev": nasdaq_num(r.get("lastYearEPS")),
                        "when": text(r.get("time")).replace("time-", ""), "cap": cap,
                    })
    if not ok:
        raise RuntimeError("Nasdaq earnings calendar timed out")
    with lock:
        state["earnings"] = sorted(rows, key=lambda r: (r["date"], -r["cap"]))[:80]


def fred_series(spec):
    series_id, label, how, unit = spec
    df = get_obb().economy.fred_series(series_id, start_date=date.today() - timedelta(days=900), provider="fred").to_df()
    raw = [(d, num(v)) for d, v in df.iloc[:, 0].items()]
    values = transform([(d, v) for d, v in raw if v is not None], how)
    return {"id": series_id, "label": label, "unit": unit, "date": str(values[-1][0])[:10],
            "value": values[-1][1], "prev": values[-2][1], "history": [v for _, v in values[-24:]]}


def refresh_macro():
    def safe(spec):
        try:
            return fred_series(spec)
        except Exception:
            return None

    rows = [r for r in detail_pool.map(safe, MACRO) if r]
    if not rows:
        raise RuntimeError("FRED returned nothing (check the key)")
    with lock:
        state["macro"] = rows


def refresh_oil():
    rows = oil_inventories(KEYS.get("EIA_API_KEY"))
    with lock:
        if state["oil"] and rows[0]["date"] < state["oil"][0]["date"]:
            raise RuntimeError("EIA returned an older oil report")
        state["oil"] = rows


def refresh_gas():
    # EIA's public report file: the keyed API route for this series times out.
    with urlopen("https://ir.eia.gov/ngs/wngsr.json", timeout=30) as response:
        report = json.loads(response.read().decode("utf-8-sig"))
    rows = [{
        "label": item["name"].title(), "value": num(item["data"][0][1]),
        "change": num(item["calculated"]["net_change"]),
        "vs_avg": num(item["calculated"]["pct-chg_5yr-avg"]), "date": item["data"][0][0],
    } for item in report["series"] if "salt" not in item["name"].lower()]
    with lock:
        state["gas"] = rows


def loop(name, every, fn):
    while True:
        started = time.time()
        ok = False
        try:
            fn()
            ok = True
            with lock:
                state["updated"][name] = time.time()
                state["errors"][name] = None
        except Exception as exc:
            with lock:
                state["errors"][name] = redact(f"{type(exc).__name__}: {exc}")[:180]
        wait = every if ok else min(every, 120)
        time.sleep(max(5, wait - (time.time() - started)))


app = FastAPI(docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"))
# EXTRA_ALLOWED_HOSTS adds names this server may be reached by, separated by commas, for example
# a Raspberry Pi's Tailscale names. pi/install.sh sets it.
EXTRA_HOSTS = [h.strip() for h in os.environ.get("EXTRA_ALLOWED_HOSTS", "").split(",") if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *EXTRA_HOSTS])
cache = {}


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Only this page may change the portfolio. Another site open in the same browser
    could otherwise send a request here, since the host check passes for 127.0.0.1."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin, site = request.headers.get("origin"), request.headers.get("sec-fetch-site")
        if (origin is not None and origin.split("://")[-1] != request.headers.get("host")) or \
                site not in (None, "same-origin", "none"):
            return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
    return await call_next(request)


def cached(key, ttl, fn):
    hit = cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fn()
    if len(cache) > 300:
        cache.clear()
    cache[key] = (time.time(), value)
    return value


def check(symbol):
    symbol = symbol.strip().upper()
    if not SYMBOL_RE.match(symbol):
        raise HTTPException(400, "bad symbol")
    return symbol


@app.get("/api/health")
def health(check_version: bool = False):
    status = "ready"
    if check_version:
        status = "current" if START_VERSION == server_version(HERE) else "stale"
    return Response(f"market-terminal {status}", media_type="text/plain", headers={"Cache-Control": "no-store"})


@app.get("/")
def index():
    return FileResponse(HERE / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/favicon.ico")
def favicon():
    return FileResponse(HERE / "icons/favicon.ico", media_type="image/x-icon")


@app.get("/favicon.svg")
def vector_icon():
    return FileResponse(HERE / "macos/AppIcon.svg", media_type="image/svg+xml")


@app.get("/apple-touch-icon.png")
def touch_icon():
    return FileResponse(HERE / "icons/apple-touch-icon.png", media_type="image/png")


@app.get("/api/sector/{etf}")
def api_sector(etf: str):
    etf = etf.upper()
    if etf not in dict(FUNDS):
        raise HTTPException(404, "Unknown sector ETF")
    try:
        return sector_map(etf)
    except Exception as exc:
        raise HTTPException(502, "Could not load ETF holdings from State Street.") from exc


@app.get("/api/state")
def api_state():
    with lock:
        return {**state, "quotes": dict(state["quotes"]), "updated": dict(state["updated"]),
                "errors": dict(state["errors"]), "groups": GROUPS, "now": time.time()}


# range -> (interval, Yahoo range, cache seconds)
RANGES = {"1D": ("1m", "5d", 15), "5D": ("5m", "5d", 60), "1M": ("60m", "1mo", 120),
          "6M": ("1d", "6mo", 600), "1Y": ("1d", "1y", 600), "5Y": ("1wk", "5y", 3600)}


@app.get("/api/live")
def api_live():
    return {"status": stream.status, "trades": stream.snapshot()}


@app.get("/api/chart")
def api_chart(symbol: str, range: str = "1D"):
    symbol = check(symbol)
    stream.watch(symbol)
    if range not in RANGES:
        raise HTTPException(400, "bad range")
    interval, span, ttl = RANGES[range]

    def load():
        bars = history(symbol, interval, span)
        if range == "1D":  # several days are requested so weekends still show a session
            bars = [bar for bar in bars if bar["t"][:10] == bars[-1]["t"][:10]]
        return bars

    try:
        return {"symbol": symbol, "range": range, "bars": cached(("chart", symbol, range), ttl, load)}
    except Exception as exc:
        raise HTTPException(502, f"no chart data for {symbol} ({type(exc).__name__})")


# --- chart candles -------------------------------------------------------------

class Recent:
    """A cache that drops the least recently used entries, for windows of candles."""

    def __init__(self, size):
        self.items, self.size, self.lock = OrderedDict(), size, threading.Lock()

    def get(self, key, ttl, fn):
        with self.lock:
            hit = self.items.get(key)
            if hit and time.time() - hit[0] < ttl:
                self.items.move_to_end(key)
                return hit[1]
        value = fn()
        with self.lock:
            self.items[key] = (time.time(), value)
            self.items.move_to_end(key)
            while len(self.items) > self.size:
                self.items.popitem(last=False)
        return value


windows = Recent(400)
# Seconds before the newest candles of each interval are fetched again.
FRESH = {"1m": 5, "5m": 15, "15m": 15, "1h": 30, "4h": 30, "1d": 60, "1wk": 300, "1mo": 300}
BINANCE = "https://data-api.binance.vision/api/v3/klines"
CURSOR = {"1s": re.compile(r"^\d{1,12}$"), "date": re.compile(r"^\d{4}-\d{2}-\d{2}$")}


def exchange(symbol):
    """Yahoo's facts about a symbol: its exchange's time zone, first trade date and so on."""
    return windows.get(("meta", symbol), 6 * 3600, lambda: yahoo(symbol, interval="1d", range="5d")[0])


def zone_of(meta):
    try:
        return ZoneInfo(meta.get("exchangeTimezoneName") or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def yahoo_window(symbol, interval, end, zone, today):
    """Candles for the window of days that ends (exclusive) on the date end."""
    yahoo_interval, days, kept, _ = INTERVALS[interval]
    first, last = midnight(end - timedelta(days=days), zone), midnight(end, zone)
    if kept:  # Yahoo refuses intraday data older than this
        first = max(first, time.time() - kept * DAY + 3600)
    if first >= last:
        return []

    def load():
        meta, rows = yahoo(symbol, interval=yahoo_interval, period1=int(first),
                           period2=int(min(last, time.time() + DAY)))
        candles = clean(rows, meta, first, last, interval, zone)
        return four_hours(candles) if interval == "4h" else candles

    # Windows that ended before today never change.
    ttl = 6 * 3600 if end <= today else FRESH[interval]
    return windows.get(("window", symbol, interval, end.isoformat()), ttl, load)


def yahoo_bars(symbol, interval, before, meta, zone):
    """The newest window of candles that has any, or the first one with candles before
    the cursor `before`. The cursor in the answer asks for the window before that."""
    _, days, kept, _ = INTERVALS[interval]
    today = datetime.now(zone).date()
    first_trade = meta.get("firstTradeDate")
    if kept:
        oldest = today - timedelta(days=kept)
    elif isinstance(first_trade, (int, float)):
        oldest = local_day(first_trade + offset(first_trade, zone))
    else:
        oldest = date(1900, 1, 1)
    end = date.fromisoformat(before) if before else window_end(today, days)
    candles = []
    for _ in range(10):  # skip windows without trading, such as a weekend of minutes
        if end <= oldest:
            break
        candles = yahoo_window(symbol, interval, end, zone, today)
        end -= timedelta(days=days)
        if candles:
            break
    more = end > oldest
    return {"bars": candles, "cursor": end.isoformat() if more else None, "more": more}


def yahoo_since(symbol, interval, since, zone):
    """Candles from chart time since on, to keep the newest candles up to date."""
    yahoo_interval, _, kept, step = INTERVALS[interval]
    now = time.time()
    behind = now - (since - offset(now, zone))
    if behind / step > 3000 or (kept and behind > min(kept * DAY - 3600, 7 * DAY)):
        return {"reset": True}  # too far behind: the page loads the chart again
    # Start a few candles early: Yahoo leaves out a candle still forming at period1.
    start = since - offset(now, zone) - 3 * min(step, DAY)
    if interval == "4h":  # four-hour candles are counted from the start of each day
        start = midnight(local_day(since), zone) - 3600

    def load():
        meta, rows = yahoo(symbol, interval=yahoo_interval, period1=int(start), period2=int(now + DAY))
        candles = clean(rows, meta, start, now + DAY, interval, zone)
        if interval == "4h":
            candles = four_hours(candles)
        return [c for c in candles if c[0] >= since]

    return {"bars": windows.get(("since", symbol, interval, since), FRESH[interval], load)}


def binance(params):
    response = session().get(BINANCE, params=params, timeout=10)
    if response.status_code == 400:  # a pair Binance doesn't list
        raise LookupError("unknown pair")
    response.raise_for_status()
    return response.json()


def binance_symbol(symbol):
    """The Binance pair to use for a crypto symbol's one-second candles, if it still trades."""
    pair = binance_pair(symbol)
    if not pair:
        return None

    def check():
        try:
            rows = binance({"symbol": pair, "interval": "1s", "limit": 1})
        except LookupError:
            return ""
        return pair if rows and int(rows[-1][0]) / 1000 > time.time() - DAY else ""

    try:
        return windows.get(("pair", pair), DAY, check) or None
    except Exception:  # Binance unreachable: fall back to the live trades
        return None


def second_bars(symbol, before, since, zone):
    """One-second candles: from Binance for crypto, which keeps years of them, otherwise
    built here from Finnhub's live trades since the server started watching the symbol."""
    off = offset(time.time(), zone)
    pair = binance_symbol(symbol)
    if pair:
        source = f"Binance {pair[:-4]}/USDT"
        query = {"symbol": pair, "interval": "1s", "limit": 1000}
        if since is not None:
            start = since - off
            if start < time.time() - 900:
                return {"reset": True}
            return {"bars": binance_candles(binance({**query, "startTime": start * 1000}), zone), "source": source}
        if before:
            rows = windows.get(("binance", pair, before), 6 * 3600,
                               lambda: binance({**query, "endTime": int(before) * 1000 - 1}))
        else:
            rows = binance(query)
        return {"bars": binance_candles(rows, zone), "cursor": str(int(rows[0][0]) // 1000) if rows else None,
                "more": bool(rows), "source": source}
    if not stream.streams(symbol):
        note = ("1-second candles need a Finnhub key in keys.env, except for crypto." if stream.status == "no key"
                else "1-second candles are available for crypto, US stocks and the main FX pairs.")
        return {"bars": [], "cursor": None, "more": False, "note": note}

    def shift(rows):
        return [[t + off, *rest] for t, *rest in rows]

    if since is not None:
        return {"bars": shift(stream.candles(symbol, since=since - off)[0]), "source": "Finnhub live trades"}
    rows, older = stream.candles(symbol, before=int(before) if before else None)
    return {"bars": shift(rows), "cursor": str(rows[0][0]) if older else None, "more": older,
            "source": "Finnhub live trades", "note": "" if rows else "Waiting for trades."}


@app.get("/api/bars")
def api_bars(symbol: str, interval: str = "1d", before: str = "", since: int | None = None):
    """Candles for the chart. With no cursor, the newest ones; with before (the cursor
    from the previous answer), older ones; with since (a chart time), the candles from
    then on, so the page can keep the newest candles up to date.

    Each candle is [chart time, open, high, low, close, volume], chart time being the
    exchange's wall clock in seconds. off is the exchange's UTC offset right now."""
    symbol = check(symbol)
    if interval != "1s" and interval not in INTERVALS:
        raise HTTPException(400, "bad interval")
    if before and not CURSOR["1s" if interval == "1s" else "date"].match(before):
        raise HTTPException(400, "bad cursor")
    stream.watch(symbol)
    try:
        meta = exchange(symbol)
        zone = zone_of(meta)
        if interval == "1s":
            result = second_bars(symbol, before, since, zone)
        elif since is not None:
            result = yahoo_since(symbol, interval, since, zone)
        else:
            result = yahoo_bars(symbol, interval, before, meta, zone)
    except Exception as exc:
        raise HTTPException(502, f"no chart data for {symbol} ({type(exc).__name__})")
    return {"symbol": symbol, "interval": interval, "off": offset(time.time(), zone), **result}


@app.get("/api/detail")
def api_detail(symbol: str):
    symbol = check(symbol)

    def first(fn):
        try:
            row = fn().to_df().iloc[0].to_dict()
        except Exception:
            return {}
        return {k: (v if isinstance(v, str) else num(v)) for k, v in row.items()}

    def load():
        quote_f = detail_pool.submit(first, lambda: get_obb().equity.price.quote(symbol, provider="yfinance"))
        metrics_f = detail_pool.submit(first, lambda: get_obb().equity.fundamental.metrics(symbol, provider="yfinance"))
        news_f = detail_pool.submit(company_news, symbol, 10)
        try:
            news = news_f.result()
        except Exception:
            news = []
        return {"symbol": symbol, "quote": quote_f.result(), "metrics": metrics_f.result(), "news": news}

    return cached(("detail", symbol), 60, load)


def consensus(symbol):
    r = get_obb().equity.estimates.consensus(symbol, provider="yfinance").to_df().iloc[0].to_dict()
    return {
        "low": num(r.get("target_low")), "high": num(r.get("target_high")),
        "mean": num(r.get("target_consensus")), "price": num(r.get("current_price")),
        "rating": text(r.get("recommendation")), "analysts": num(r.get("number_of_analysts")),
    }


def short_interest(symbol):
    df = get_obb().equity.shorts.short_interest(symbol, provider="finra").to_df()
    rows = df.sort_values("settlement_date").tail(24).to_dict("records")
    last = rows[-1]
    return {
        "date": text(last.get("settlement_date"))[:10], "shares": num(last.get("current_short_position")),
        "change_pct": num(last.get("change_pct")), "days_to_cover": num(last.get("days_to_cover")),
        "history": [num(r.get("current_short_position")) for r in rows],
    }


def filings(symbol):
    df = get_obb().equity.fundamental.filings(symbol=symbol, provider="sec", limit=40).to_df()
    items = []
    for r in df.to_dict("records"):
        url = text(r.get("filing_detail_url")) or text(r.get("report_url"))
        items.append({
            "date": text(r.get("filing_date"))[:10], "form": text(r.get("report_type")),
            "title": text(r.get("primary_doc_description")), "items": text(r.get("items")),
            "url": url if url.startswith("https://www.sec.gov/") else "",
        })
    return sorted(items, key=lambda i: i["date"], reverse=True)[:40]


@app.get("/api/research")
def api_research(symbol: str):
    symbol = check(symbol)
    # FINRA and the SEC only cover US listings.
    us = not (any(ch in symbol for ch in ".^=") or symbol.endswith("-USD"))

    def load():
        jobs = {"consensus": detail_pool.submit(consensus, symbol)}
        if us:
            jobs["short"] = detail_pool.submit(short_interest, symbol)
            jobs["filings"] = detail_pool.submit(filings, symbol)
        result = {"symbol": symbol, "us": us, "consensus": None, "short": None, "filings": None}
        for key, job in jobs.items():
            try:
                result[key] = job.result()
            except Exception:  # no coverage for this symbol, or the source is down
                pass
        return result

    return cached(("research", symbol), 900, load)


# --- portfolio ---------------------------------------------------------------

book = Book(os.environ.get("PORTFOLIO_FILE") or HERE / "portfolio.json")


@app.get("/portfolio")
def portfolio_page():
    return FileResponse(HERE / "portfolio.html", headers={"Cache-Control": "no-store"})


def epoch(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def daily_closes(symbol, start):
    """Daily FX or index observations in exchange-local dates, oldest first."""
    def load():
        meta, rows = yahoo(symbol, interval="1d", period1=epoch(start), period2=int(time.time()))
        zone = zone_of(meta)
        closes = {datetime.fromtimestamp(stamp, zone).date().isoformat(): close
                  for stamp, _, _, _, close, _ in rows if close and close > 0}
        if not closes:
            raise ValueError("no closes")
        return sorted(closes.items())
    return cached(("closes", symbol, start.isoformat()), 900, load)


def fx_pair(iso, base, fetch):
    """Try the inverse pair when the direct pair is unavailable."""
    try:
        return fetch(f"{iso}{base}=X"), False
    except Exception:
        return fetch(f"{base}{iso}=X"), True


def fx_rates(isos, base, starts):
    """Spot and historical availability are independent."""
    def spot(symbol):
        q = cached(("q", symbol), 60, lambda: quote(symbol))
        if q["last"] <= 0 or (date.today() - date.fromisoformat(q["date"])).days > 7:
            raise ValueError("invalid or stale FX")
        return q["last"]

    def one(iso):
        if iso == base:
            return iso, 1.0, [], []
        now, history, issues = None, [], []
        try:
            last, inverse = fx_pair(iso, base, spot)
            now = 1 / last if inverse else last
        except Exception:
            issues.append(f"No current {iso}/{base} rate")
        if iso in starts:
            try:
                series, inverse = fx_pair(iso, base, lambda s: daily_closes(s, starts[iso]))
                history = [(d, 1 / c if inverse else c) for d, c in series if c and c > 0]
            except Exception:
                issues.append(f"No {iso}/{base} FX history")
        return iso, now, history, issues

    return list(pool.map(one, isos))


BENCHMARKS = {"^AXJO": "AUD", "^GSPC": "USD"}


@app.get("/api/portfolio")
def api_portfolio(base: str = "AUD", benchmark: str = "^AXJO", lookthrough: bool = False):
    base = base.upper()
    if not CURRENCY_RE.fullmatch(base) or benchmark not in BENCHMARKS:
        raise HTTPException(400, "bad currency or benchmark")
    try:
        entries = book.entries()
    except BookError as exc:
        raise HTTPException(500, str(exc))
    errors = []
    today = date.today()

    def one(symbol):
        try:
            return symbol, cached(("q", symbol), 30, lambda: quote(symbol))
        except Exception:
            return symbol, None

    symbols = {e["symbol"] for e in entries if e["kind"] in ("buy", "sell")}
    quotes = {s: q for s, q in pool.map(one, sorted(symbols)) if q}
    starts, isos = {}, set()
    for entry in entries:
        iso, _ = journal.units(entry, quotes)
        if iso and iso != base:
            isos.add(iso)
            if entry["date"]:
                first = date(int(entry["date"][:4]), 1, 1) - timedelta(days=10)
                starts[iso] = min(starts.get(iso, first), first)
    fx_now, histories = {base: 1.0}, {}
    for iso, now, series, issues in fx_rates(sorted(isos), base, starts):
        fx_now[iso], histories[iso] = now, series
        errors.extend(issues)

    result = journal.replay(entries, quotes, fx_now, histories, base, today.isoformat())
    perf = result["performance"]
    perf["benchmark"] = benchmark
    stale = [h["symbol"] for h in result["holdings"] if h["date"]
             and (today - date.fromisoformat(h["date"])).days > 7]
    if stale:
        errors.append("Prices over 7 days old. Returns hidden for " + ", ".join(stale))
        perf["return_pct"] = None
    if perf["return_pct"] is not None:
        iso = BENCHMARKS[benchmark]
        start = date.fromisoformat(perf["start"]) - timedelta(days=10)
        if iso != base and (iso not in starts or starts[iso] > start):
            _, fx_now[iso], histories[iso], _ = fx_rates([iso], base, {iso: start})[0]
        try:
            prices = daily_closes(benchmark, start)
        except Exception:
            perf["error"] = f"No price history for {benchmark}"
        else:
            try:
                journal.compare(result, benchmark, iso, prices, histories.get(iso), fx_now.get(iso))
            except ValueError as exc:
                perf["error"] = str(exc)
    errors.extend(result.pop("warnings"))
    if lookthrough:
        result["exposure"] = exposure.analyze(result["holdings"], quotes)
    # Reports can contain thousands of securities. The payload is already JSON-safe.
    result.update(errors=errors, funds=funds.SUPPORTED, now=time.time())
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.get("/api/lookup")
def api_lookup(symbol: str, day: str = ""):
    """Name, currency and a closing price: on or before day when given, else the latest."""
    symbol = check(symbol)
    try:
        day = parse_day(day) if day else None
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    def load():
        if day:
            when = datetime.fromisoformat(day).date()
            meta, bars = chart(symbol, interval="1d", period1=epoch(when - timedelta(days=10)),
                               period2=epoch(when + timedelta(days=1)))
            bars = [bar for bar in bars if bar["t"][:10] <= day]
            if not bars:
                raise LookupError
        else:
            meta, bars = chart(symbol, interval="1d", range="5d")
        return {"symbol": symbol, "name": meta.get("longName") or meta.get("shortName") or "",
                "exchange": meta.get("fullExchangeName") or meta.get("exchangeName") or "",
                "currency": meta.get("currency") or "", "close": bars[-1]["c"], "date": bars[-1]["t"][:10]}

    try:
        return cached(("lookup", symbol, day), 3600 if day else 60, load)
    except LookupError:
        raise HTTPException(404, f"no price for {symbol} on or before {day}")
    except Exception:
        raise HTTPException(404, f"Yahoo Finance has no data for {symbol}")


class LotIn(BaseModel):
    symbol: str = Field(max_length=20)
    quantity: float | None = None
    price: float | None = None
    date: str | None = Field(default=None, max_length=20)
    fees: float | None = None
    note: str | None = Field(default=None, max_length=400)


def lot_from(body):
    try:
        return clean_lot(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def edit_book(fn, *args):
    try:
        return fn(*args)
    except BookError as exc:
        raise HTTPException(500, str(exc))
    except KeyError:
        raise HTTPException(404, "that entry no longer exists")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/portfolio/lots")
def api_add_lot(body: LotIn):
    return edit_book(book.add, [lot_from(body)])[0]


@app.put("/api/portfolio/lots/{lot_id}")
def api_update_lot(lot_id: str, body: LotIn):
    return edit_book(book.update, lot_id, lot_from(body))


class EventIn(BaseModel):
    kind: str
    date: str = Field(max_length=10)
    symbol: str | None = Field(default=None, max_length=20)
    quantity: float | None = None
    price: float | None = None
    fees: float | None = None
    currency: str | None = Field(default=None, max_length=3)
    amount: float | None = None
    note: str | None = Field(default=None, max_length=400)


def event_from(body):
    try:
        return clean_event(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/portfolio/events")
def api_add_event(body: EventIn):
    return edit_book(book.add, [event_from(body)])[0]


@app.put("/api/portfolio/events/{entry_id}")
def api_update_event(entry_id: str, body: EventIn):
    return edit_book(book.update, entry_id, event_from(body))


@app.delete("/api/portfolio/events/{lot_id}")
@app.delete("/api/portfolio/lots/{lot_id}")
def api_delete_lot(lot_id: str):
    edit_book(book.delete, lot_id)
    return {"ok": True}


class ImportIn(BaseModel):
    csv: str = Field(max_length=5_000_000)
    replace: bool = False


@app.post("/api/portfolio/import")
def api_import(body: ImportIn):
    try:
        lots, skipped, warnings = parse_csv(body.csv)
    except ValueError as exc:
        raise HTTPException(400, f"Couldn't read the file: {exc}.")
    # A file with nothing usable never empties the portfolio, even with replace.
    added = edit_book(book.add, lots, body.replace) if lots else []
    sells = sum(e.get("kind") == "sell" for e in added)
    return {"added": len(added), "sells": sells, "replaced": body.replace and bool(lots),
            "skipped": skipped, "warnings": warnings}


@app.get("/api/portfolio/export")
def api_export():
    try:
        lots = book.lots()
    except BookError as exc:
        raise HTTPException(500, str(exc))
    return Response(to_csv(lots), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="portfolio-{date.today().isoformat()}.csv"',
        "Cache-Control": "no-store"})


# --- watchlist ---------------------------------------------------------------
# Kept next to the portfolio, so every device that opens the terminal shares it.

watchlist = Watchlist(book.path.with_name("watchlist.json"))


class WatchlistChange(BaseModel):
    add: str | None = Field(default=None, max_length=20)
    remove: str | None = Field(default=None, max_length=20)
    start: list[str] | None = Field(default=None, max_length=200)


def watchlist_reply(fn, *args, **kwargs):
    try:
        return JSONResponse({"symbols": fn(*args, **kwargs)}, headers={"Cache-Control": "no-store"})
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(500, f"Couldn't use {watchlist.path.name}: {exc}")


@app.get("/api/watchlist")
def api_watchlist():
    return watchlist_reply(watchlist.symbols)


@app.post("/api/watchlist")
def api_watchlist_change(body: WatchlistChange):
    return watchlist_reply(watchlist.change, add=body.add, remove=body.remove, start=body.start)


if __name__ == "__main__":
    for args in (("quotes", QUOTE_EVERY, refresh_quotes), ("news", NEWS_EVERY, refresh_news),
                 ("curve", CURVE_EVERY, refresh_curve),
                 ("earnings", EARNINGS_EVERY, refresh_earnings)):
        threading.Thread(target=loop, args=args, daemon=True).start()
    # Credentials stay in memory; nothing is written to ~/.openbb_platform.
    if KEYS.get("FRED_API_KEY"):
        threading.Thread(target=loop, args=("macro", 3600, refresh_macro), daemon=True).start()
    threading.Thread(target=loop, args=("oil", 3 * 3600, refresh_oil), daemon=True).start()
    threading.Thread(target=loop, args=("gas", 3 * 3600, refresh_gas), daemon=True).start()
    stream.start([s for group in ("stocks", "sectors") for s, _ in GROUPS[group]], LIVE_24H)
    print(f"\n  Terminal running at http://127.0.0.1:{PORT}   (Ctrl+C to stop)\n")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
