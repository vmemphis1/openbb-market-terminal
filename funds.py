"""Dated, public issuer reports. Only allowlisted funds are sent to providers."""

import csv
import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO, StringIO

from curl_cffi import requests

import sectors

SPDR = {**dict(sectors.FUNDS), "SPY": "", "SPDW": "", "SPEM": ""}
BETA = {"A200.AX", "BGBL.AX", "NDQ.AX", "DHHF.AX"}
ISHARES = {
    "IVV": "https://www.ishares.com/us/products/239726/ishares-core-s-p-500-etf/latest-holdings.csv",
    "IOZ.AX": "https://www.blackrock.com/au/products/251852/ishares-core-s-p-asx-200-etf/"
              "1478358644060.ajax?fileType=csv&fileName=IOZ_holdings&dataType=fund",
    "IVV.AX": "https://www.blackrock.com/au/products/275304/fund/"
              "1478358644060.ajax?fileType=csv&fileName=IVV_holdings&dataType=fund",
}
VANGUARD = {
    "VAS.AX": "8205", "VGS.AX": "8212", "VDHG.AX": "8221", "VTS.AX": "0970", "VEU.AX": "0991",
    "VGAD.AX": "8213", "VISM.AX": "8227", "VOO": "0968", "VTI": "0970", "VT": "3141",
    "VXUS": "3369", "VEU": "0991",
}
# Internal, non-exchange-listed equity sleeves of VDHG. Bonds remain uncovered.
SLEEVES = {"VANAUST": "8100", "VANINSH": "8116", "VANISIF": "8101", "VGINSCI": "8118", "VANEMER": "8109"}
SUPPORTED = sorted(set(SPDR) | BETA | set(ISHARES) | set(VANGUARD) | {"QQQ", "QUAL.AX"})

# Only normalize known listing conventions. A Bloomberg exchange code is not a domicile.
MARKETS = {
    "US": "US", "UW": "US", "UQ": "US", "UN": "US", "UP": "US", "AT": "AU",
    "JP": "JP", "JT": "JP", "CN": "CA", "CT": "CA", "GY": "DE", "GR": "DE", "LN": "GB",
    "SW": "CH", "SE": "CH", "SS": "SE", "FP": "FR", "NA": "NL", "HK": "HK", "IM": "IT",
    "DC": "DK", "NO": "NO", "FH": "FI", "SP": "SG", "BB": "BE", "SM": "ES", "SQ": "ES",
}
COUNTRIES = dict(zip(
    "AU US GB CA DE CH JP FR NL SE DK FI KR TW HK CN IT SG NZ IN NO BE IL ES IE BR MX ZA AT PT PL".split(),
    ("Australia|United States|United Kingdom|Canada|Germany|Switzerland|Japan|France|Netherlands|Sweden|"
     "Denmark|Finland|South Korea|Taiwan|Hong Kong|China|Italy|Singapore|New Zealand|India|Norway|Belgium|"
     "Israel|Spain|Ireland|Brazil|Mexico|South Africa|Austria|Portugal|Poland").split("|")
))

# Broad display groups for issuer industry labels. Leave unrecognized industries unclassified.
GROUPS = {
    "Information Technology": "Technology|Technology Hardware & Equipment|Technology Hardware, Storage & Peripherals|"
                              "Software|Software & Computer Services|IT Services|Semiconductors & Semiconductor Equipment|"
                              "Communications Equipment|Electronic Equipment, Instruments & Components",
    "Communication Services": "Communication|Comm. Services|Media|Entertainment|Interactive Media & Services|"
                              "Telecommunications Service Providers|Diversified Telecommunication Services|"
                              "Wireless Telecommunication Services",
    "Health Care": "Healthcare|Health Care Equipment & Supplies|Health Care Providers|Health Care Providers & Services|"
                   "Health Care Technology|Medical Equipment & Services|Pharmaceuticals|Pharmaceuticals & Biotechnology|"
                   "Life Sciences Tools & Services|Biotechnology",
    "Financials": "Banks|Insurance|Life Insurance|Non-life Insurance|Financial Services|Consumer Finance|"
                  "Finance & Credit Services|Capital Markets|Investment Banking & Brokerage Services",
    "Real Estate": "Real Estate Management & Development|Real Estate Investment & Services|Real Estate Investment Trusts",
    "Energy": "Oil, Gas & Coal|Oil, Gas & Consumable Fuels|Energy Equipment & Services",
    "Utilities": "Electricity|Electric Utilities|Gas Utilities|Multi-Utilities|Gas, Water & Multi-utilities|Water Utilities",
    "Materials": "Chemicals|Construction Materials|Containers & Packaging|Metals & Mining|Industrial Metals & Mining|"
                 "Precious Metals & Mining|Industrial Materials|Paper & Forest Products",
    "Consumer Staples": "Cons. Staples|Food Products|Food Producers|Consumer Staples Distribution & Retail|"
                        "Beverages|Tobacco|Personal Care Products|Household Products|Personal Care, Drug & Grocery Stores",
    "Consumer Discretionary": "Cons. Discr.|Automobiles|Automobile Components|Automobiles & Parts|Broadline Retail|"
                              "Specialty Retail|Retailers|Travel & Leisure|Hotels, Restaurants & Leisure|Leisure Goods|"
                              "Leisure Products|Household Durables|Textiles, Apparel & Luxury Goods|Consumer Services",
    "Industrials": "Aerospace & Defense|Air Freight & Logistics|Building Products|Commercial Services & Supplies|"
                   "Construction & Engineering|Electrical Equipment|General Industrials|Ground Transportation|"
                   "Industrial Conglomerates|Industrial Engineering|Industrial Support Services|Industrial Transportation|"
                   "Machinery|Marine Transportation|Passenger Airlines|Professional Services|Trading Companies & Distributors|"
                   "Transportation Infrastructure",
}
SECTORS = {label: group for group, labels in GROUPS.items() for label in [group, *labels.split("|")]}


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    name: str
    weight: float
    sector: str = ""
    country: str = ""
    nested: bool = False


@dataclass(frozen=True)
class Report:
    source: str
    day: date
    positions: list[Position]


def listing(symbol, market):
    ticker = symbol.strip().upper()
    if market == "US":
        return re.sub(r"[./ ]", "-", ticker)
    if market == "AU":
        return ticker + ".AX"
    return f"{market}:{ticker}"


def bloomberg(ticker):
    symbol, exchange = ticker.rsplit(" ", 1)
    return listing(symbol, MARKETS.get(exchange, "BBG-" + exchange))


def stock(symbol, name, weight, sector="", country=""):
    group = "Real Estate" if (sector or "").endswith(" REITs") else SECTORS.get(sector, "")
    location = COUNTRIES.get(country, country) if country not in ("-", None) else ""
    return Position(symbol, name, float(weight), group, "United Kingdom" if location == "Britain" else location)


def vanguard(symbol, data):
    rows = data["data"]
    day, = {date.fromisoformat(r["effectiveDate"]) for r in rows}
    positions = []
    for r in rows:
        ticker, weight = r["ticker"], r["marketValPercent"]
        if not ticker or not weight or ticker == "-":
            continue
        if symbol == "VDHG.AX":
            child = ticker + ".AX" if ticker in ("VAS", "VGS", "VGAD", "VISM", "VAF", "VBND") else ticker
            positions.append(Position(child, r["name"], float(weight), nested=True))
        elif r["countryCode"]:
            key = listing(ticker, r["countryCode"])
            positions.append(stock(key, r["name"], weight, r["sectorName"], r["countryCode"]))
    return Report("Vanguard", day, positions)


def csv_report(symbol, content):
    rows = list(csv.reader(StringIO(content.decode("utf-8-sig"))))
    # IVV.AX publishes both its wrapper and the underlying stocks. Read only the latter.
    headers = [i for i, row in enumerate(rows) if row and row[0] == "Ticker"]
    i = headers[-1]
    records = [dict(zip(rows[i], r)) for r in rows[i + 1:] if len(r) == len(rows[i])]
    meta = {r[0]: r[1] for r in rows[:i] if len(r) == 2}
    positions = []
    if symbol in BETA:
        if meta["Fund ASX Code"] != symbol.removesuffix(".AX"):
            raise ValueError("Wrong fund")
        for r in records:
            if symbol == "DHHF.AX":
                if " " in r["Ticker"]:
                    positions.append(Position(bloomberg(r["Ticker"]), r["Name"], float(r["Weight (%)"]), nested=True))
            elif r["Asset Class"] == "Equities" and " " in r["Ticker"]:
                positions.append(stock(bloomberg(r["Ticker"]), r["Name"], r["Weight (%)"], r["Sector"], r["Country"]))
        return Report("Betashares", date.fromisoformat(meta["Date"]), positions)

    if symbol == "IVV.AX" and (len(headers) != 2 or rows[headers[0] + 1][0] != "IVV"):
        raise ValueError("Missing underlying holdings")
    if symbol == "IVV" and "iShares Core S&P 500 ETF" not in rows[0]:
        raise ValueError("Wrong fund")
    market = "AU" if symbol == "IOZ.AX" else "US"
    fmt = "%b %d, %Y" if symbol == "IVV" else "%d-%b-%Y"
    day = datetime.strptime(meta["Fund Holdings as of"], fmt).date()
    for r in records:
        weight = r.get("Weight (%)", r.get("Market Weight"))
        if r["Asset Class"] == "Equity" and weight not in ("-", "") and r["Ticker"] not in ("", "-", "IVV"):
            positions.append(stock(listing(r["Ticker"], market), r["Name"], weight, r["Sector"], r["Location"]))
    return Report("iShares", day, positions)


def invesco(data):
    if data["cusip"] != "QQQ" or len(data["holdings"]) != data["totalNumberOfHoldings"]:
        raise ValueError("Incomplete QQQ holdings")
    positions = [stock(listing(r["ticker"], "US"), r["issuerName"], r["percentageOfTotalNetAssets"])
                 for r in data["holdings"] if r["securityTypeCode"] in ("COM", "ADR", "DRNY") and r["ticker"]]
    return Report("Invesco", date.fromisoformat(data["effectiveDate"]), positions)


def vaneck(content):
    import openpyxl
    book = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        rows = iter(book.active.values)
        day = datetime.strptime(next(rows)[0], "All Fund Holdings as at %d/%m/%Y").date()
        next(rows)
        if next(rows)[-1] != "% of Net Assets":
            raise ValueError("Unknown weight units")
        positions = [stock(bloomberg(r[2]), r[1], r[5].removesuffix("%"))
                     for r in rows if r[0] and r[2].strip() != "--" and r[5].endswith("%")]
        return Report("VanEck", day, positions)
    finally:
        book.close()


def download(symbol):
    def get(url):
        response = requests.get(url, timeout=15, impersonate="chrome")
        response.raise_for_status()
        return response

    if symbol in SPDR:
        stamp, rows = sectors.fetch_holdings(symbol)
        day = datetime.strptime(stamp, "As of %d-%b-%Y").date()
        positions = [stock(r["symbol"], r["name"], r["weight"], SPDR[symbol]) for r in rows]
        return Report("State Street", day, positions)
    if symbol in VANGUARD or symbol in SLEEVES:
        fund_id = VANGUARD.get(symbol) or SLEEVES[symbol]
        url = f"https://www.vanguard.com.au/personal/api/data/products/holdings-download/{fund_id}"
        return vanguard(symbol, get(url).json())
    if symbol in BETA:
        ticker = symbol.removesuffix(".AX")
        return csv_report(symbol, get(f"https://www.betashares.com.au/files/csv/{ticker}_Portfolio_Holdings.csv").content)
    if symbol in ISHARES:
        return csv_report(symbol, get(ISHARES[symbol]).content)
    if symbol == "QQQ":
        return invesco(get("https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/QQQ/"
                           "holdings/fund?idType=ticker&productType=ETF").json())
    if symbol == "QUAL.AX":
        return vaneck(get("https://www.vaneck.com.au/etf/equity/qual/downloads/holdings/").content)
    raise ValueError("Unsupported fund")


def validate(report, today):
    # Monthly Vanguard files can be several weeks behind daily holdings.
    limit = 62 if report.source == "Vanguard" else 7
    if not 0 <= (today - report.day).days <= limit:
        return f"Outside {limit}-day window ({report.day})"
    if any(not math.isfinite(r.weight) or r.weight < 0 or r.weight > 100 for r in report.positions):
        return "Invalid weights"
    if not 90 <= sum(r.weight for r in report.positions) <= 101:
        return "Incomplete or inconsistent holdings"
    return ""


_cache = {}
_locks = {symbol: threading.Lock() for symbol in [*SUPPORTED, *SLEEVES]}


def load(symbol):
    """Cache only public fund data, never portfolio amounts. Recheck dates even on cache hits."""
    with _locks[symbol]:
        now = time.monotonic()
        if symbol not in _cache or now >= _cache[symbol][0]:
            try:
                report = download(symbol)
            except Exception:
                report = None
            _cache[symbol] = now + (21600 if report else 300), report
        report = _cache[symbol][1]
        issue = validate(report, date.today()) if report else "Issuer data unavailable"
        return issue or report
