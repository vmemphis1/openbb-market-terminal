"""Portfolio holdings: storage in portfolio.json, CSV import and export, and P&L.

Nothing here touches the network. server.py fetches prices and exchange rates
from Yahoo and passes them to value().
"""

import csv
import io
import json
import math
import os
import re
import shutil
import threading
import uuid
from bisect import bisect_right
from datetime import date, datetime
from pathlib import Path

SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,14}$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
MAX_NUMBER = 1e15
MAX_LOTS = 5000

# Yahoo quotes some markets in minor units: London in pence, Johannesburg in cents.
MINOR_UNITS = {"GBp": "GBP", "GBX": "GBP", "ZAc": "ZAR", "ZAC": "ZAR", "ILA": "ILS"}


def money(currency):
    """The ISO code for a quote currency, and how many quote units make one of it."""
    if currency in MINOR_UNITS:
        return MINOR_UNITS[currency], 100
    return (currency or "").upper(), 1


def finite(value):
    if value is None or value == "":
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and abs(value) < MAX_NUMBER else None


def parse_day(text):
    """A purchase date as YYYY-MM-DD. Raises ValueError for anything else or a future date."""
    try:
        day = date.fromisoformat(str(text).strip()[:10])
    except ValueError:
        raise ValueError(f"date '{text}' not understood (use YYYY-MM-DD)") from None
    if day > date.today():
        raise ValueError("date can't be in the future")
    if day.year < 1900:
        raise ValueError("date is too early")
    return day.isoformat()


def clean_lot(symbol, quantity, price, date=None, fees=None, note=None):
    """A validated lot, or ValueError with a message for the person entering it."""
    symbol = str(symbol or "").strip().upper()
    if not SYMBOL_RE.match(symbol):
        raise ValueError(f"'{symbol}' is not a valid Yahoo symbol" if symbol else "symbol is missing")
    quantity, price = finite(quantity), finite(price)
    fees = finite(fees) if fees not in (None, "") else 0.0
    if quantity is None or quantity <= 0:
        raise ValueError("quantity must be more than zero")
    if price is None or price < 0:
        raise ValueError("buy price is missing")
    if fees is None or fees < 0:
        raise ValueError("fees can't be negative")
    day = parse_day(date) if date else None
    return {"symbol": symbol, "quantity": quantity, "price": price, "date": day,
            "fees": fees, "note": str(note or "").strip()[:200]}


class BookError(Exception):
    """portfolio.json exists but can't be used. Nothing is written until it is fixed."""


class Book:
    """Lots (one per purchase) kept in a JSON file. Every write is atomic and keeps
    the previous version as <name>.bak."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _read(self):
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text("utf-8"))["lots"]
            lots = []
            for i, item in enumerate(raw):
                fields = {k: item.get(k) for k in ("symbol", "quantity", "price", "date", "fees", "note")}
                lots.append({"id": str(item.get("id") or f"lot{i}"), **clean_lot(**fields)})
            return lots
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise BookError(f"{self.path.name} could not be read ({exc}). "
                            "Fix or move the file, then reload the page.") from None

    def _write(self, lots):
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "lots": lots}, indent=1), "utf-8")
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_name(self.path.name + ".bak"))
        os.replace(tmp, self.path)

    def lots(self):
        with self.lock:
            return self._read()

    def add(self, new, replace=False):
        with self.lock:
            current = self._read()  # also refuses to replace a file that can't be read
            if replace:
                current = []
            if len(current) + len(new) > MAX_LOTS:
                raise ValueError(f"a portfolio can hold at most {MAX_LOTS} lots")
            added = [{"id": uuid.uuid4().hex[:12], **lot} for lot in new]
            self._write(current + added)
            return added

    def update(self, lot_id, lot):
        with self.lock:
            lots = self._read()
            for i, old in enumerate(lots):
                if old["id"] == lot_id:
                    lots[i] = {"id": lot_id, **lot}
                    self._write(lots)
                    return lots[i]
            raise KeyError(lot_id)

    def delete(self, lot_id):
        with self.lock:
            lots = self._read()
            kept = [lot for lot in lots if lot["id"] != lot_id]
            if len(kept) == len(lots):
                raise KeyError(lot_id)
            self._write(kept)


# --- CSV ---------------------------------------------------------------------

# Accepted column names, best first. Yahoo's export has both "Date" (of the quote)
# and "Trade Date", and both "Current Price" and "Purchase Price".
COLUMNS = {
    "symbol": ("symbol", "ticker", "ticker symbol", "code", "security code", "asx code", "instrument", "security"),
    "quantity": ("quantity", "qty", "shares", "units", "holding", "holdings", "no. of shares", "number of shares"),
    "price": ("purchase price", "buy price", "price paid", "average price", "avg price", "average cost",
              "avg cost", "cost price", "unit cost", "cost per share", "cost per unit", "price"),
    "date": ("trade date", "purchase date", "buy date", "date acquired", "acquired", "date"),
    "fees": ("commission", "brokerage", "fees", "fee"),
    "note": ("comment", "comments", "note", "notes"),
}
YAHOO_HEADER = ["Symbol", "Current Price", "Date", "Time", "Change", "Open", "High", "Low", "Volume",
                "Trade Date", "Purchase Price", "Quantity", "Commission", "High Limit", "Low Limit", "Comment"]
NUMBER_RE = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def header_key(name):
    name = re.sub(r"\(.*?\)", " ", name.replace("﻿", "").replace("_", " ").lower())
    return " ".join(name.split())


def csv_number(text):
    text = (text or "").replace(",", "").replace("$", "").replace(" ", "")
    match = NUMBER_RE.search(text)
    return float(match.group()) if match else None


def csv_date(text):
    """Dates as Yahoo writes them (20240315) or in common spreadsheet forms.
    Slashed dates with the year last are read day first, as in Australia,
    unless the middle number is over 12."""
    text = (text or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d{8}", text):
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m:
        return f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}"
    m = re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text)
    if m:
        a, b = int(m[1]), int(m[2])
        day, month = (b, a) if b > 12 else (a, b)
        return f"{m[3]}-{month:02d}-{day:02d}"
    for pattern in ("%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"date '{text}' not understood")


def parse_csv(text):
    """Lots from a Yahoo Finance portfolio export or a similar CSV.

    Returns (lots, skipped, warnings); skipped and warnings are lists of
    {"line", "symbol", "reason"} for rows that were left out or changed."""
    text = text.lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    while rows and not any(cell.strip() for cell in rows[0]):
        rows.pop(0)
    if not rows:
        raise ValueError("the file is empty")
    header = [header_key(h) for h in rows[0]]
    where = {}
    for field, names in COLUMNS.items():
        for name in names:
            if name in header:
                where[field] = header.index(name)
                break
    missing = [label for field, label in (("symbol", "Symbol"), ("quantity", "Quantity"),
                                          ("price", "Purchase Price")) if field not in where]
    if missing:
        listed = ", ".join(missing[:-1]) + " or " + missing[-1] if len(missing) > 1 else missing[0]
        raise ValueError(f"no {listed} column found")

    lots, skipped, warnings = [], [], []
    for line, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        cell = lambda field: row[where[field]].strip() if field in where and where[field] < len(row) else ""
        symbol = cell("symbol").upper()
        note = {"line": line, "symbol": symbol}
        if cell("quantity") == "":
            skipped.append({**note, "reason": "no quantity (a watchlist row)"})
            continue
        if cell("price") == "":
            skipped.append({**note, "reason": "no purchase price"})
            continue
        try:
            day = csv_date(cell("date"))
        except ValueError as exc:
            warnings.append({**note, "reason": f"{exc}, so it was imported without a date"})
            day = None
        try:
            lot = clean_lot(symbol, csv_number(cell("quantity")), csv_number(cell("price")), None,
                            csv_number(cell("fees")) or 0, cell("note"))
        except ValueError as exc:
            skipped.append({**note, "reason": str(exc)})
            continue
        if day:
            try:
                lot["date"] = parse_day(day)
            except ValueError as exc:
                warnings.append({**note, "reason": f"{exc}, so it was imported without a date"})
        lots.append(lot)
        if len(lots) > MAX_LOTS:
            raise ValueError(f"the file has more than {MAX_LOTS} holdings")
    return lots, skipped, warnings


def plain(number):
    """A number for CSV without exponent notation."""
    return f"{number:.10f}".rstrip("0").rstrip(".") if number else "0"


def to_csv(lots):
    """Lots in the column layout of a Yahoo Finance portfolio export."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(YAHOO_HEADER)
    for lot in lots:
        row = dict.fromkeys(YAHOO_HEADER, "")
        row.update({"Symbol": lot["symbol"], "Trade Date": (lot.get("date") or "").replace("-", ""),
                    "Purchase Price": plain(lot["price"]), "Quantity": plain(lot["quantity"]),
                    "Commission": plain(lot.get("fees") or 0), "Comment": lot.get("note") or ""})
        writer.writerow(row.values())
    return out.getvalue()


# --- P&L ---------------------------------------------------------------------

def close_on(series, day):
    """The last close on or before day from [(YYYY-MM-DD, close)], oldest first.
    A day before the series starts gets its first close."""
    if not series:
        return None
    i = bisect_right([d for d, _ in series], day) - 1
    return series[max(i, 0)][1]


def pct(part, whole):
    return part / whole * 100 if whole else None


def value(lots, quotes, fx_now, fx_buy, base):
    """P&L per lot, per holding (all lots of one symbol) and for the whole portfolio.

    quotes: symbol -> {"last", "chg", "pct", "date", "currency", "name"}, missing when
        Yahoo had no price.
    fx_now: ISO currency -> units of base for one unit today, missing when unknown.
    fx_buy: lot id -> the same rate on the purchase date. Lots without one (no date,
        or the rate history failed) use today's rate, so they show no currency effect.

    Buy price and fees are in the currency the instrument is quoted in. Amounts in
    base currency count the cost at the purchase-date rate and the value at today's,
    so their P&L includes currency moves; fx_effect is that part of it.
    """
    groups = {}
    for lot in lots:
        groups.setdefault(lot["symbol"], []).append(lot)

    holdings = []
    for symbol, group in groups.items():
        q = quotes.get(symbol)
        iso, scale = money(q["currency"]) if q else ("", 1)
        rate = fx_now.get(iso) if q else None
        rows = []
        for lot in sorted(group, key=lambda lot: lot.get("date") or "9999"):
            cost = lot["quantity"] * lot["price"] + (lot.get("fees") or 0)
            row = {**lot, "cost": cost, "value": None, "pnl": None, "pnl_pct": None, "cost_base": None,
                   "value_base": None, "pnl_base": None, "pnl_pct_base": None, "fx_effect": None, "fx_buy": None}
            if q:
                row["value"] = lot["quantity"] * q["last"]
                row["pnl"] = row["value"] - cost
                row["pnl_pct"] = pct(row["pnl"], cost)
            if rate is not None:
                buy = fx_buy.get(lot["id"]) or rate
                row["cost_base"] = cost / scale * buy
                row["value_base"] = row["value"] / scale * rate
                row["pnl_base"] = row["value_base"] - row["cost_base"]
                row["pnl_pct_base"] = pct(row["pnl_base"], row["cost_base"])
                row["fx_effect"] = cost / scale * (rate - buy)
                row["fx_buy"] = buy
            rows.append(row)

        quantity = sum(r["quantity"] for r in rows)
        cost = sum(r["cost"] for r in rows)
        h = {"symbol": symbol, "name": q.get("name", "") if q else "", "currency": q["currency"] if q else "",
             "iso": iso, "quantity": quantity, "cost": cost, "avg_cost": cost / quantity,
             "last": q["last"] if q else None, "chg": q["chg"] if q else None, "pct": q["pct"] if q else None,
             "date": q["date"] if q else None, "value": None, "pnl": None, "pnl_pct": None,
             "priced": rate is not None, "fx_now": rate, "cost_base": None, "value_base": None, "pnl_base": None,
             "pnl_pct_base": None, "fx_effect": None, "day_base": None, "weight": None, "lots": rows}
        if q:
            h["value"] = quantity * q["last"]
            h["pnl"] = h["value"] - cost
            h["pnl_pct"] = pct(h["pnl"], cost)
        if h["priced"]:
            for key in ("cost_base", "value_base", "fx_effect"):
                h[key] = sum(r[key] for r in rows)
            h["pnl_base"] = h["value_base"] - h["cost_base"]
            h["pnl_pct_base"] = pct(h["pnl_base"], h["cost_base"])
            h["day_base"] = quantity * q["chg"] / scale * rate
        holdings.append(h)

    priced = [h for h in holdings if h["priced"]]
    total = sum(h["value_base"] for h in priced)
    for h in priced:
        h["weight"] = pct(h["value_base"], total)
    holdings.sort(key=lambda h: (not h["priced"], -(h["value_base"] or 0), h["symbol"]))

    cost = sum(h["cost_base"] for h in priced)
    day = sum(h["day_base"] for h in priced)
    totals = {"value": total, "cost": cost, "pnl": total - cost, "pnl_pct": pct(total - cost, cost),
              "day": day, "day_pct": pct(day, total - day), "fx_effect": sum(h["fx_effect"] for h in priced),
              "foreign": any(h["iso"] != base for h in priced), "lots": len(lots),
              "unpriced": [h["symbol"] for h in holdings if not h["priced"]]}

    by_currency = {}
    for h in priced:
        by_currency[h["iso"]] = by_currency.get(h["iso"], 0) + h["value_base"]
    currencies = sorted(({"currency": c, "value": v, "weight": pct(v, total)} for c, v in by_currency.items()),
                        key=lambda c: -c["value"])
    return {"base": base, "holdings": holdings, "totals": totals, "currencies": currencies}
