"""Portfolio holdings: storage in portfolio.json, CSV import and export, and P&L.

Nothing here touches the network. server.py fetches prices and exchange rates
from Yahoo and passes them through journal.replay().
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
from collections import defaultdict, deque
from datetime import date, datetime
from decimal import Decimal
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
        raise ValueError("price must be zero or more")
    if fees is None or fees < 0:
        raise ValueError("fees can't be negative")
    day = parse_day(date) if date else None
    return {"symbol": symbol, "quantity": quantity, "price": price, "date": day,
            "fees": fees, "note": str(note or "").strip()[:200]}


def clean_event(kind, date, symbol=None, quantity=None, price=None, fees=None,
                currency=None, amount=None, note=None):
    """Non-purchase journal entries. Trades use quote units, cash uses major units."""
    if not date:
        raise ValueError("a date is required")
    if kind == "sell":
        return {"kind": kind, **clean_lot(symbol, quantity, price, date, fees, note)}
    if kind not in ("deposit", "withdrawal", "distribution", "fee"):
        raise ValueError("unknown entry type")
    raw_currency = str(currency or "").strip()
    currency = raw_currency.upper()
    if not CURRENCY_RE.fullmatch(currency) or currency in MINOR_UNITS or raw_currency in MINOR_UNITS:
        raise ValueError("use a three-letter major currency, e.g. AUD or GBP")
    amount = finite(amount)
    if amount is None or amount <= 0:
        raise ValueError("amount must be positive")
    entry = {"kind": kind, "date": parse_day(date), "currency": currency,
             "amount": amount, "note": str(note or "").strip()[:200]}
    if kind == "distribution":
        symbol = str(symbol or "").strip().upper()
        if not SYMBOL_RE.fullmatch(symbol):
            raise ValueError("enter the symbol that paid the distribution")
        entry["symbol"] = symbol
    return entry


# Stable within a type and date. Undated legacy purchases are opening positions.
ORDER = ("deposit", "distribution", "buy", "sell", "fee", "withdrawal")


def chronological(entries):
    return sorted(entries, key=lambda e: (e["date"] or "", ORDER.index(e["kind"])))


def match_sales(entries):
    """Return open lots and each sale's consumed slices. Never mutate original buys."""
    queues = defaultdict(deque)
    sales = {}

    def slice_of(lot, units):
        return {**lot, "quantity": float(units),
                "fees": float(Decimal(str(lot["fees"])) * units / Decimal(str(lot["quantity"])))}

    for entry in chronological(entries):
        kind = entry["kind"]
        if kind not in ("buy", "sell"):
            continue
        queue = queues[entry["symbol"]]
        units = Decimal(str(entry["quantity"]))
        if kind == "buy":
            queue.append((entry, units))
            continue
        taken = sales[entry["id"]] = []
        while units:
            if not queue:
                raise ValueError(f"sale on {entry['date']} exceeds {entry['symbol']} held on that date")
            lot, available = queue.popleft()
            used = min(available, units)
            taken.append(slice_of(lot, used))
            if available > used:
                queue.appendleft((lot, available - used))
            units -= used
    return [slice_of(lot, units) for queue in queues.values() for lot, units in queue], sales


class BookError(Exception):
    """portfolio.json exists but can't be used. Nothing is written until it is fixed."""


class Book:
    """Original purchases plus optional journal events. Revalidate before every write."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _read(self):
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if data.get("version", 1) not in (1, 2):
                raise ValueError("unsupported portfolio version")
            if not isinstance(data["lots"], list) or not isinstance(data.get("events", []), list):
                raise ValueError("expected lists of purchases and events")
            entries = []
            for i, item in enumerate(data["lots"]):
                fields = {k: item.get(k) for k in ("symbol", "quantity", "price", "date", "fees", "note")}
                entries.append({"kind": "buy", "id": str(item.get("id") or f"lot{i}"), **clean_lot(**fields)})
            for item in data.get("events", []):
                fields = {k: v for k, v in item.items() if k != "id"}
                entries.append({"id": str(item["id"]), **clean_event(**fields)})
            if len({e["id"] for e in entries}) != len(entries):
                raise ValueError("duplicate entry IDs")
            match_sales(entries)
            return entries
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise BookError(f"{self.path.name} could not be read ({exc}). "
                            "Fix or move the file, then reload the page.") from None

    def _write(self, entries):
        match_sales(entries)
        lots = [{k: v for k, v in e.items() if k != "kind"} for e in entries if e["kind"] == "buy"]
        events = [e for e in entries if e["kind"] != "buy"]
        data = {"version": 1, "lots": lots}
        if events:
            data.update(version=2, events=events)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=1), "utf-8")
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_name(self.path.name + ".bak"))
        os.replace(tmp, self.path)

    def entries(self):
        with self.lock:
            return self._read()

    def lots(self):
        remaining, _ = match_sales(self.entries())
        return [{k: v for k, v in lot.items() if k != "kind"} for lot in remaining]

    def add(self, new, replace=False):
        with self.lock:
            current = self._read()
            if replace:
                if any(e["kind"] not in ("buy", "sell") for e in current):
                    raise ValueError("CSV replacement is disabled while cash entries exist")
                # An export of open lots would otherwise erase the sales history.
                if any(e["kind"] == "sell" for e in current) and not any(e.get("kind") == "sell" for e in new):
                    raise ValueError("the journal has sales but this file has none, so replacing would erase them")
                current = []
            buy_count = sum(e.get("kind", "buy") == "buy" for e in current + new)
            if max(buy_count, len(current) + len(new) - buy_count) > MAX_LOTS:
                raise ValueError(f"a portfolio can hold at most {MAX_LOTS} buys and {MAX_LOTS} other entries")
            added = [{"id": uuid.uuid4().hex[:12], **lot} for lot in new]
            self._write(current + [{"kind": "buy", **e} for e in added])
            return added

    def update(self, lot_id, lot):
        with self.lock:
            entries = self._read()
            for i, old in enumerate(entries):
                if old["id"] == lot_id:
                    if old["kind"] != lot.get("kind", "buy"):
                        raise ValueError("entry type cannot be changed")
                    result = {"id": lot_id, **lot}
                    entries[i] = {"kind": "buy", **result}
                    self._write(entries)
                    return result
            raise KeyError(lot_id)

    def delete(self, lot_id):
        with self.lock:
            entries = self._read()
            kept = [e for e in entries if e["id"] != lot_id]
            if len(kept) == len(entries):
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
    "kind": ("transaction type", "trade type", "buy/sell", "side", "action"),
}
KINDS = {"": "buy", "buy": "buy", "b": "buy", "bought": "buy", "sell": "sell", "s": "sell", "sold": "sell"}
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
    """Buys and sells from a Yahoo Finance portfolio export or a similar CSV.

    Returns (trades, skipped, warnings). Sells have "kind": "sell" and buys have no
    kind. Rows without a transaction type are buys. skipped and warnings are lists of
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
        kind = KINDS.get(cell("kind").lower())
        if kind is None:
            skipped.append({**note, "reason": f"transaction type '{cell('kind')}' is not supported"})
            continue
        if kind == "sell":
            try:
                # Some brokers write sold quantities as negatives.
                lots.append(clean_event("sell", csv_date(cell("date")), symbol, abs(csv_number(cell("quantity")) or 0),
                                        csv_number(cell("price")), csv_number(cell("fees")) or 0,
                                        note=cell("note")))
            except ValueError as exc:
                skipped.append({**note, "reason": f"sale not imported: {exc}"})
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

def dated_close(series, day):
    """An exact close or a recent prior observation, never a future one."""
    if not day or not series:
        return None, None
    i = bisect_right(series, day, key=lambda pair: pair[0]) - 1
    if i >= 0:
        observed, rate = series[i]
        if (date.fromisoformat(day) - date.fromisoformat(observed)).days <= 7 and rate and rate > 0 and math.isfinite(rate):
            return observed, rate
    return None, None


def close_on(series, day):
    return dated_close(series, day)[1]


def known_sum(values):
    """Do not present a subtotal as a complete result."""
    values = list(values)
    return None if None in values else sum(values)


def pct(part, whole):
    return part / whole * 100 if whole else None


def value(lots, quotes, fx_now, fx_buy, base):
    """P&L per lot, per holding (all lots of one symbol) and for the whole portfolio.

    quotes: symbol -> {"last", "chg", "pct", "date", "currency", "name"}, missing when
        Yahoo had no price.
    fx_now: ISO currency -> units of base for one unit today, missing when unknown.
    fx_buy: lot id -> the same rate on the purchase date. Missing foreign rates
        leave base cost, gain and FX effect unknown even when current value is known.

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
        rate = 1.0 if iso == base else fx_now.get(iso)
        if not rate or rate < 0 or not math.isfinite(rate):
            rate = None
        rows = []
        for lot in sorted(group, key=lambda lot: lot.get("date") or "9999"):
            cost = lot["quantity"] * lot["price"] + (lot.get("fees") or 0)
            row = {**lot, "cost": cost, "value": None, "pnl": None, "pnl_pct": None, "cost_base": None,
                   "value_base": None, "pnl_base": None, "pnl_pct_base": None, "fx_effect": None, "fx_buy": None}
            if q:
                row["value"] = lot["quantity"] * q["last"]
                row["pnl"] = row["value"] - cost
                row["pnl_pct"] = pct(row["pnl"], cost)
            buy = 1.0 if iso == base else fx_buy.get(lot["id"])
            if buy and buy > 0 and math.isfinite(buy):
                row["cost_base"] = cost / scale * buy
                row["fx_buy"] = buy
            if rate is not None:
                row["value_base"] = row["value"] / scale * rate
            if rate is not None and row["cost_base"] is not None:
                row["pnl_base"] = row["value_base"] - row["cost_base"]
                row["pnl_pct_base"] = pct(row["pnl_base"], row["cost_base"])
                row["fx_effect"] = cost / scale * (rate - buy)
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
        for key in ("cost_base", "value_base", "fx_effect", "pnl_base"):
            h[key] = known_sum(r[key] for r in rows)
        if h["pnl_base"] is not None:
            h["pnl_pct_base"] = pct(h["pnl_base"], h["cost_base"])
        if h["priced"]:
            h["day_base"] = quantity * q["chg"] / scale * rate
        holdings.append(h)

    priced = [h for h in holdings if h["priced"]]
    total = sum(h["value_base"] for h in priced)
    for h in priced:
        h["weight"] = pct(h["value_base"], total)
    holdings.sort(key=lambda h: (not h["priced"], -(h["value_base"] or 0), h["symbol"]))

    cost = known_sum(h["cost_base"] for h in holdings)
    pnl = known_sum(h["pnl_base"] for h in holdings)
    day = sum(h["day_base"] for h in priced)
    totals = {"value": total, "cost": cost, "pnl": pnl, "pnl_pct": pct(pnl, cost) if pnl is not None else None,
              "day": day, "day_pct": pct(day, total - day), "fx_effect": known_sum(h["fx_effect"] for h in holdings),
              "foreign": any(h["iso"] != base for h in priced), "lots": len(lots),
              "unpriced": [h["symbol"] for h in holdings if not h["priced"]]}

    by_currency = {}
    for h in priced:
        by_currency[h["iso"]] = by_currency.get(h["iso"], 0) + h["value_base"]
    currencies = sorted(({"currency": c, "value": v, "weight": pct(v, total)} for c, v in by_currency.items()),
                        key=lambda c: -c["value"])
    return {"base": base, "holdings": holdings, "totals": totals, "currencies": currencies}
