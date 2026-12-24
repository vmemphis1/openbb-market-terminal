"""Look through priced open positions, preserving the original non-cash denominator."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import funds
from funds import Position, Report

pool = ThreadPoolExecutor(max_workers=5)


def reports_for(holdings):
    """Fetch public reports once per fund. Only one level of nested funds is supported."""
    roots = {h["symbol"] for h in holdings if h["weight"] and h["symbol"] in funds.SUPPORTED}
    # Match listings against dated reference files for classifications only.
    # Reference-only funds never contribute weights.
    reference = set()
    direct = {h["symbol"] for h in holdings if h["weight"] and h.get("instrument") == "EQUITY"
              and h["symbol"] not in roots}
    if any(s.endswith(".AX") for s in direct) and not roots.intersection({"VAS.AX", "IOZ.AX", "A200.AX"}):
        reference.add("A200.AX")
    if (any("." not in s for s in direct) or any(funds.SPDR.get(s) for s in roots)
            or roots.intersection({"SPY", "QQQ"})):
        reference.add("IVV")
    if "QUAL.AX" in roots:
        reference.add("BGBL.AX")
    reports = {}

    def fetch(symbols):
        keys = sorted(symbols - reports.keys())
        reports.update(zip(keys, pool.map(funds.load, keys)))

    fetch(roots | reference)
    children = {p.symbol for r in reports.values() if isinstance(r, Report)
                for p in r.positions if p.nested}
    fetch(children.intersection(set(funds.SUPPORTED) | set(funds.SLEEVES)))
    return reports, reference - roots


def aggregate(holdings, reports, reference=()):
    """Weights are percentage points of priced holdings throughout. Never scale a partial report up."""
    positions, sources = {}, []
    classifications = {"sector": {}, "country": {}}
    # Prefer the newest available label for each field, independent of portfolio order.
    valid = (r for r in reports.values() if isinstance(r, Report))
    for report in sorted(valid, key=lambda r: r.day):
        for p in report.positions:
            if p.sector:
                classifications["sector"][p.symbol] = p.sector
            if p.country:
                classifications["country"][p.symbol] = p.country

    def add(p, origin, weight):
        if weight <= 0:
            return
        row = positions.setdefault(p.symbol, {"symbol": p.symbol, "name": p.name, "weight": 0, "via": {}})
        row["weight"] += weight
        row["via"][origin] = row["via"].get(origin, 0) + weight

    def expand(symbol, weight, origin, source):
        report = reports.get(symbol)
        if not isinstance(report, Report):
            source["issue"] = report or "No equity breakdown"
            return
        source.update(provider=report.source, date=report.day.isoformat())
        for p in report.positions:
            part = weight * p.weight / 100
            if not p.nested:
                add(p, origin, part)
                source["covered"] += part
            elif "children" in source and p.symbol != origin:
                child = {"symbol": p.symbol, "name": p.name, "weight": part, "covered": 0}
                source["children"].append(child)
                expand(p.symbol, part, origin, child)
                source["covered"] += child["covered"]

    for h in holdings:
        symbol, weight = h["symbol"], h["weight"]
        source = {"symbol": symbol, "weight": weight, "covered": 0, "children": []}
        sources.append(source)
        if weight is None:
            source["issue"] = "No price, FX or positive holdings total"
        elif symbol in funds.SUPPORTED:
            expand(symbol, weight, symbol, source)
        elif h.get("instrument") == "EQUITY":
            add(Position(symbol, h.get("name", ""), weight), "Direct", weight)
            source.update(provider="Direct equity", covered=weight)
        else:
            source["issue"] = "Unsupported ETF" if h.get("instrument") == "ETF" else "No verified equity classification"

    groups = {"sector": defaultdict(float), "country": defaultdict(float)}
    for symbol, row in positions.items():
        for field, weights in groups.items():
            label = classifications[field].get(symbol, "")
            row[field] = label
            if label:
                weights[label] += row["weight"]
    ranked = sorted(positions.values(), key=lambda r: (-r["weight"], r["symbol"]))
    return {"positions": ranked, "sources": sources, "groups": groups,
            "references": [{"symbol": s, "date": reports[s].day.isoformat() if isinstance(reports[s], Report) else None}
                           for s in sorted(reference)],
            "covered": sum(r["weight"] for r in ranked),
            "overlap": sum(r["weight"] for r in ranked if len(r["via"]) > 1)}


def analyze(holdings, quotes):
    enriched = [{**h, "instrument": quotes.get(h["symbol"], {}).get("instrument")} for h in holdings]
    return aggregate(enriched, *reports_for(enriched))
