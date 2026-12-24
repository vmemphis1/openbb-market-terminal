"""Pure replay of the investment journal. All market data comes from server.py."""

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

from portfolio import chronological, dated_close, known_sum, match_sales, money, pct, value


# Yahoo drops delisted crypto pairs, but the pair names its own currency. The list is
# explicit because share classes and warrants also use a hyphen (BRK-B, XYZ-WTA).
PAIR_RE = re.compile(r".+-(AUD|USD|EUR|GBP|CAD|NZD|JPY|CHF|SGD|HKD|INR|KRW)")


def units(entry, quotes):
    if "currency" in entry:
        return entry["currency"], 1
    currency = quotes.get(entry["symbol"], {}).get("currency")
    if not currency and (pair := PAIR_RE.fullmatch(entry["symbol"])):
        currency = pair[1]
    return money(currency)


def trade_amount(entry):
    """Gross consideration and attached fee, in the instrument's quote units."""
    return Decimal(str(entry["quantity"])) * Decimal(str(entry["price"])), Decimal(str(entry["fees"]))


def converted(amount, rate):
    return float(amount) * rate if rate is not None else None


def replay(entries, quotes, fx_now, histories, base, today):
    """Run FIFO and native-currency cash ledgers over the same immutable snapshot."""
    remaining, sales = match_sales(entries)
    balances = defaultdict(Decimal)
    rates, rows, warnings = {}, [], set()
    incomplete = False

    for entry in chronological(entries):
        kind, day = entry["kind"], entry["date"]
        iso, scale = units(entry, quotes)
        observed, rate = (day, 1) if iso == base else dated_close(histories.get(iso), day)
        rates[entry["id"]] = rate
        if not day:
            warnings.add("Undated buys treated as opening lots. FIFO order is estimated. Add dates for returns.")
        if not iso:
            warnings.add(f"Unknown quote currency for {entry['symbol']}. Cash ledger incomplete.")
            incomplete = True
        elif rate is None:
            warnings.add(f"Missing historical {iso}/{base} FX. Affected amounts unavailable.")

        row = {**entry, "iso": iso, "fx": rate, "fx_date": observed, "external": 0}
        if kind in ("buy", "sell"):
            gross, fee = trade_amount(entry)
            delta = ((-gross if kind == "buy" else gross) - fee) / scale
            row["quote_unit"] = quotes.get(entry["symbol"], {}).get("currency") or iso
            if kind == "sell":
                parts = sales[entry["id"]]
                costs = [sum(trade_amount(part)) / scale for part in parts]
                basis = known_sum(converted(cost, rates[part["id"]]) for part, cost in zip(parts, costs))
                row.update(basis_base=basis, realized=float(delta - sum(costs)) if iso else None,
                           realized_base=converted(delta, rate) - basis if basis is not None and rate else None)
        else:
            delta = Decimal(str(entry["amount"]))
            if kind in ("withdrawal", "fee"):
                delta = -delta

        if iso:
            # Legacy lots have no deposit records. Only fund the uncovered purchase.
            if kind == "buy":
                funding = max(0, -delta - max(0, balances[iso]))
                row["external"] = float(funding)
                balances[iso] += funding
            elif kind in ("deposit", "withdrawal"):
                row["external"] = float(delta)
            balances[iso] += delta
            if balances[iso] < 0:
                warnings.add(f"Negative {iso} cash on {day}. Check funding before calculating returns.")
            row.update(cash_change=float(delta), balance=float(balances[iso]),
                       amount_base=converted(delta, rate), external_base=converted(row["external"], rate))
        else:
            row.update(cash_change=None, balance=None, amount_base=None, external_base=None)
        rows.append(row)

    result = value(remaining, quotes, fx_now, rates, base)
    totals = result["totals"]
    if totals["unpriced"]:
        warnings.add("Holdings subtotal excludes " + ", ".join(totals["unpriced"]))
    cash = [{"currency": iso, "amount": float(amount),
             "value": converted(amount, 1 if iso == base else fx_now.get(iso)) if amount else 0}
            for iso, amount in sorted(balances.items())]
    cash_value = None if incomplete else known_sum(c["value"] for c in cash)
    nav = None if totals["unpriced"] or incomplete else known_sum([cash_value, totals["value"]])
    flows = [r for r in rows if r["external"]]
    net = None if incomplete else known_sum(r["external_base"] for r in flows)
    complete_fx = all(r["fx"] for r in rows)
    totals.update(cash=cash_value, nav=nav, net=net,
                  realized=known_sum(r["realized_base"] for r in rows if r["kind"] == "sell"),
                  income=known_sum(r["amount_base"] for r in rows if r["kind"] == "distribution"),
                  fees=known_sum(-r["amount_base"] if r["amount_base"] is not None else None
                                 for r in rows if r["kind"] == "fee"),
                  gain=nav - net if complete_fx and nav is not None and net is not None else None)
    start = rows[0]["date"] if rows else None
    performance = {"start": start, "end": today, "return_pct": None, "capital": None}
    if (start and start < today and totals["gain"] is not None
            and all(r["balance"] >= 0 for r in rows)):
        end = date.fromisoformat(today)
        days = (end - date.fromisoformat(start)).days
        capital = sum(r["external_base"] * (end - date.fromisoformat(r["date"])).days / days for r in flows)
        if capital > 0:
            performance.update(capital=capital, return_pct=pct(totals["gain"], capital))
    if rows and performance["return_pct"] is None and start and complete_fx:
        warnings.add("Returns need a past start date, positive weighted funding and complete valuations.")
    return {**result, "cash": cash, "journal": rows, "performance": performance, "warnings": sorted(warnings)}


def compare(report, symbol, iso, prices, fx_history, fx_now):
    """Invest identical external flows in a price index. No borrowing or forward fills beyond 7 days."""
    perf = report["performance"]
    shares = 0.0
    estimated = False
    for row in report["journal"]:
        if not row["external"]:
            continue
        day = row["date"]
        observed, price = dated_close(prices, day)
        fx_day, rate = (day, 1) if iso == report["base"] else dated_close(fx_history, day)
        if not price or not rate:
            raise ValueError(f"Missing {symbol} price or FX for {day}")
        estimated |= observed != day or fx_day != day
        shares += row["external_base"] / (price * rate)
        if shares < -1e-10:
            raise ValueError(f"Withdrawal exceeds {symbol} balance on {day}")
    last_day, last = dated_close(prices, perf["end"])
    if not last or not fx_now:
        raise ValueError(f"No recent {symbol} price or FX")
    gain = shares * last * fx_now - report["totals"]["net"]
    benchmark = pct(gain, perf["capital"])
    perf.update(benchmark_pct=benchmark, excess_pp=perf["return_pct"] - benchmark,
                benchmark_date=last_day, estimated=estimated or last_day != perf["end"])
