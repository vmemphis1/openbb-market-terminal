"""State Street sector ETF weights and batched regular-session stock quotes."""

import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from io import BytesIO

from curl_cffi import requests

FUNDS = [("XLK", "Technology"), ("XLF", "Financials"), ("XLV", "Health Care"), ("XLE", "Energy"),
         ("XLY", "Cons. Discr."), ("XLP", "Cons. Staples"), ("XLI", "Industrials"),
         ("XLB", "Materials"), ("XLU", "Utilities"), ("XLRE", "Real Estate"), ("XLC", "Comm. Services")]
HOLDINGS_URL = "https://www.ssga.com/library-content/products/fund-data/etfs/us/holdings-daily-us-en-{}.xlsx"
SPARK_URL = "https://query1.finance.yahoo.com/v7/finance/spark"
locks = {ticker: threading.Lock() for ticker, _ in FUNDS}
pool = ThreadPoolExecutor(max_workers=4)
holdings_cache = {}
map_cache = {}


def parse_holdings(rows, etf):
    rows = iter(rows)
    metadata = {}
    for row in rows:
        if row[:2] == ("Name", "Ticker"):
            weight_col = row.index("Weight")
            break
        if row and row[0]:
            metadata[row[0]] = row[1]
    else:
        raise ValueError("No holding columns")
    if metadata.get("Ticker Symbol:") != etf:
        raise ValueError("Incorrect ETF")
    stocks = {}
    for row in rows:
        name, ticker = row[:2]
        weight = row[weight_col]
        # International State Street reports have no exchange field. SEDOL keeps
        # unrelated local tickers separate, including numeric Asian listings.
        if etf in ("SPDW", "SPEM"):
            sedol = row[3]
            if (ticker and ticker != "-" and re.fullmatch(r"[A-Z0-9]{7}", str(sedol))
                    and isinstance(weight, (int, float)) and math.isfinite(weight) and weight > 0):
                key = f"SEDOL:{sedol}"
                stocks[key] = {"symbol": key, "name": f"{name} ({ticker})", "weight": weight}
            continue
        # Exclude cash, money market positions, futures and non-traded rights.
        if not isinstance(ticker, str) or not re.fullmatch(r"[A-Z]{1,5}(?:[.-][A-Z])?", ticker) or ticker == "USD":
            continue
        if not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight <= 0:
            continue
        symbol = ticker.replace(".", "-")
        stocks[symbol] = {"symbol": symbol, "name": name, "weight": weight}
    if not stocks:
        raise ValueError("No stocks in holdings")
    return metadata.get("Holdings:", ""), sorted(stocks.values(), key=lambda s: -s["weight"])


def fetch_holdings(etf):
    # Import the workbook reader only when someone opens a sector.
    import openpyxl

    response = requests.get(HOLDINGS_URL.format(etf.lower()), timeout=12, impersonate="chrome")
    response.raise_for_status()
    book = openpyxl.load_workbook(BytesIO(response.content), read_only=True, data_only=True)
    try:
        return parse_holdings(book.active.values, etf)
    finally:
        book.close()


def quote_batch(symbols):
    params = {"symbols": ",".join(symbols), "range": "5d", "interval": "1d"}
    quotes = {}
    try:
        response = requests.get(SPARK_URL, params=params, timeout=8, impersonate="chrome")
        response.raise_for_status()
        items = response.json()["spark"]["result"] or []
    except (requests.RequestsError, KeyError, ValueError, TypeError):
        return quotes
    for item in items:
        try:
            meta = item["response"][0]["meta"]
            price = float(meta["regularMarketPrice"])
            pct = float(meta["regularMarketChangePercent"])
            day = datetime.fromtimestamp(meta["regularMarketTime"], UTC).date().isoformat()
            if item["symbol"] in symbols and math.isfinite(price) and price > 0 and math.isfinite(pct):
                quotes[item["symbol"]] = {"price": price, "pct": pct, "date": day}
        except (KeyError, IndexError, TypeError, ValueError, OverflowError):
            continue
    return quotes


def sector_map(etf):
    # Separate per-fund locks let multiple browsers share one refresh on a Pi.
    with locks[etf]:
        now = time.monotonic()
        if etf in map_cache and now < map_cache[etf][0]:
            return map_cache[etf][1]
        stale = False
        if etf not in holdings_cache or now >= holdings_cache[etf][0]:
            try:
                holdings_cache[etf] = (now + 6 * 3600, fetch_holdings(etf))
            except Exception:
                if etf not in holdings_cache:
                    raise
                stale = True
        as_of, stocks = holdings_cache[etf][1]
        symbols = [s["symbol"] for s in stocks]
        batches = [symbols[i:i + 20] for i in range(0, len(symbols), 20)]
        quotes = {}
        for batch in pool.map(quote_batch, batches):
            quotes.update(batch)
        if not quotes and etf in map_cache:
            result = {**map_cache[etf][1], "stale": True}
        else:
            day = max((q["date"] for q in quotes.values()), default=None)
            # A halted stock may still have yesterday's change at the next open.
            quotes = {s: q for s, q in quotes.items() if q["date"] == day}
            result = {"etf": etf, "holdingsDate": as_of, "date": day, "stale": stale,
                      "stocks": [{**s, **quotes.get(s["symbol"], {})} for s in stocks]}
        map_cache[etf] = (now + (60 if quotes else 15), result)
        return result
