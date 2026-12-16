"""Keys from keys.env, plus the Finnhub live trade stream."""

import asyncio
import json
import re
import threading
from collections import OrderedDict, deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import websockets

NY = ZoneInfo("America/New_York")
LIMIT = 50  # symbols on the Finnhub free plan
RESERVE = 5  # slots kept free for the charted symbol and watchlist tickers
US_TICKER = re.compile(r"^[A-Z]{1,5}$")
SECONDS_KEPT = 3600  # one-second candles kept per symbol for the chart's 1s view


def load_keys():
    keys = {}
    path = Path(__file__).parent / "keys.env"
    if path.exists():
        for line in path.read_text().splitlines():
            name, sep, value = line.strip().partition("=")
            value = value.strip().strip("\"'")
            if sep and value and not name.startswith("#"):
                keys[name.strip()] = value
    return keys


KEYS = load_keys()


def redact(message):
    """Provider errors can quote the request URL, which contains the key."""
    for value in KEYS.values():
        message = message.replace(value, "<key>")
    return message


def add_trade(candles, second, price, volume):
    """Add a trade to a symbol's one-second candles, each [unix second, o, h, l, c, volume]."""
    if candles and candles[-1][0] == second:
        last = candles[-1]
        last[2], last[3], last[4], last[5] = max(last[2], price), min(last[3], price), price, last[5] + volume
    elif not candles or second > candles[-1][0]:
        candles.append([second, price, price, price, price, volume])
    else:  # a late trade: Finnhub's batches can arrive slightly out of order
        for candle in reversed(candles):
            if candle[0] == second:
                candle[2], candle[3], candle[5] = max(candle[2], price), min(candle[3], price), candle[5] + volume
                break
            if candle[0] < second:
                break


class Stream:
    def __init__(self):
        self.trades = {}  # symbol -> (price, unix seconds)
        self.seconds = {}  # board symbol -> deque of one-second candles, oldest first
        self.base = []
        self.extra = OrderedDict()  # recently viewed symbols, oldest first
        self.alias = {}  # Finnhub symbol -> board symbol, for crypto and FX
        self.status = "no key"
        self.lock = threading.Lock()

    def start(self, base, around_the_clock=None):
        """base: US tickers in priority order. around_the_clock: board symbol -> Finnhub
        symbol for markets that trade outside US hours (crypto, FX); these come first."""
        around_the_clock = around_the_clock or {}
        self.alias = {finnhub: board for board, finnhub in around_the_clock.items()}
        self.base = (list(around_the_clock.values()) + [s for s in base if US_TICKER.match(s)])[:LIMIT - RESERVE]
        if KEYS.get("FINNHUB_API_KEY"):
            self.status = "connecting"
            threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True).start()

    def watch(self, symbol):
        if not US_TICKER.match(symbol) or symbol in self.base:
            return
        with self.lock:
            self.extra[symbol] = True
            self.extra.move_to_end(symbol)
            while len(self.extra) > LIMIT - len(self.base):
                dropped, _ = self.extra.popitem(last=False)
                self.seconds.pop(dropped, None)

    def wanted(self):
        with self.lock:
            return set(self.base) | set(self.extra)

    def streams(self, symbol):
        """Whether live trades come in for this board symbol, to build one-second candles."""
        return self.status != "no key" and (symbol in self.wanted() or symbol in self.alias.values())

    def candles(self, symbol, since=None, before=None, limit=900):
        """One-second candles, oldest first: those from unix second since on, or else the
        last limit before unix second before (or before now). Also returns whether older
        candles are kept."""
        with self.lock:
            kept = self.seconds.get(symbol) or ()
            if since is not None:
                out = []
                for candle in reversed(kept):
                    if candle[0] < since:
                        break
                    out.append(list(candle))
                return out[::-1], False
            rows = [c for c in kept if before is None or c[0] < before]
            return [list(c) for c in rows[-limit:]], len(rows) > limit

    def record(self, symbol, price, second, volume):
        with self.lock:
            candles = self.seconds.get(symbol)
            if candles is None:
                # A trade can still arrive for a symbol just unsubscribed: don't keep it.
                if symbol not in self.extra and symbol not in self.base and symbol not in self.alias.values():
                    return
                candles = self.seconds[symbol] = deque(maxlen=SECONDS_KEPT)
            add_trade(candles, second, price, volume)

    def snapshot(self):
        """Latest trade per symbol, flagged if it falls in regular US hours.

        Crypto and FX are keyed by their board symbol and marked h24: they have no
        session, so the page measures them against the previous daily close."""
        out = {}
        for symbol, (price, stamp) in list(self.trades.items()):
            if symbol in self.alias:
                out[self.alias[symbol]] = {"price": price, "at": stamp, "day": None, "regular": True, "h24": True}
                continue
            when = datetime.fromtimestamp(stamp, NY)
            regular = when.weekday() < 5 and 9 * 60 + 30 <= when.hour * 60 + when.minute < 16 * 60
            out[symbol] = {"price": price, "at": stamp, "day": when.date().isoformat(), "regular": regular}
        return out

    def handle(self, raw):
        message = json.loads(raw)
        if message.get("type") != "trade":
            return
        for trade in message.get("data", []):
            symbol, price, stamp = trade.get("s"), trade.get("p"), trade.get("t", 0) / 1000
            if not (symbol and price):
                continue
            if stamp >= self.trades.get(symbol, (0, 0))[1]:
                self.trades[symbol] = (float(price), stamp)
            self.record(self.alias.get(symbol, symbol), float(price), int(stamp), float(trade.get("v") or 0))

    async def _run(self):
        delay = 5
        while True:
            try:
                url = "wss://ws.finnhub.io?token=" + KEYS["FINNHUB_API_KEY"]
                async with websockets.connect(url) as socket:
                    self.status, subscribed, delay = "connected", set(), 5
                    while True:
                        wanted = self.wanted()
                        for kind, symbols in (("unsubscribe", subscribed - wanted),
                                              ("subscribe", wanted - subscribed)):
                            for symbol in symbols:
                                await socket.send(json.dumps({"type": kind, "symbol": symbol}))
                        subscribed = wanted
                        try:
                            self.handle(await asyncio.wait_for(socket.recv(), 2))
                        except TimeoutError:
                            pass
            except Exception as exc:  # never log the text: it can include the URL
                self.status = f"reconnecting ({type(exc).__name__})"
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)


stream = Stream()


# --- slower keyed data -------------------------------------------------------

# FRED series id, label, how to present it, unit
MACRO = [
    ("CPIAUCSL", "CPI inflation y/y", "yoy", "%"), ("CPILFESL", "Core CPI y/y", "yoy", "%"),
    ("UNRATE", "Unemployment", "level", "%"), ("PAYEMS", "Payrolls m/m", "diff", "K"),
    ("ICSA", "Jobless claims", "thousands", "K"), ("A191RL1Q225SBEA", "Real GDP q/q ann.", "level", "%"),
    ("DFF", "Fed funds", "level", "%"), ("T10Y2Y", "10Y minus 2Y", "level", "%"),
    ("BAMLH0A0HYM2", "High yield spread", "level", "%"), ("MORTGAGE30US", "30Y mortgage", "level", "%"),
]


def transform(series, how):
    """series is a list of (date, value), oldest first."""
    if how == "yoy":  # match on the date: months can be missing
        by_date = dict(series)
        return [(d, (v / by_date[d.replace(year=d.year - 1)] - 1) * 100)
                for d, v in series if d.replace(year=d.year - 1) in by_date]
    if how == "diff":
        return [(d, v - series[i][1]) for i, (d, v) in enumerate(series[1:])]
    if how == "thousands":
        return [(d, v / 1000) for d, v in series]
    return series
