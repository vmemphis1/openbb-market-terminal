"""Candles for the chart at any size, cut into windows of history so the page can keep
loading older candles as it is dragged back. No network here: server.py does the fetching."""

import re
from datetime import date, datetime, timedelta, timezone

DAY = 86400
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

# Chart interval -> (Yahoo interval, days per window, days of history Yahoo keeps for
# that interval or None for all of it, seconds per candle). Windows are whole days in
# the exchange's time zone, on a fixed grid, so a window is always cut the same way
# and can be cached. Window sizes keep each answer to a few thousand candles at most.
INTERVALS = {
    "1m": ("1m", 2, 30, 60),
    "5m": ("5m", 7, 60, 300),
    "15m": ("15m", 15, 60, 900),
    "1h": ("60m", 60, 730, 3600),
    "4h": ("60m", 180, 730, 4 * 3600),
    "1d": ("1d", 4 * 365, None, DAY),
    "1wk": ("1wk", 20 * 365, None, 7 * DAY),
    "1mo": ("1mo", 40 * 365, None, 31 * DAY),
}


def offset(stamp, zone):
    """UTC offset in seconds at a unix time. Built from EPOCH rather than
    datetime.fromtimestamp, which fails on Windows for times before 1970."""
    return int((EPOCH + timedelta(seconds=stamp)).astimezone(zone).utcoffset().total_seconds())


def local_day(local):
    """The exchange date of a chart time (exchange wall-clock seconds)."""
    return date(1970, 1, 1) + timedelta(days=local // DAY)


def day_seconds(day):
    """A date as chart time: its midnight in exchange wall-clock seconds."""
    return (day - date(1970, 1, 1)).days * DAY


def midnight(day, zone):
    """Unix time of the start of a date in the exchange's time zone."""
    return datetime(day.year, day.month, day.day, tzinfo=zone).timestamp()


def window_end(today, days):
    """End (exclusive) of the window that holds today."""
    return today + timedelta(days=days - today.toordinal() % days)


def month_key(local):
    day = local_day(local)
    return day.year * 12 + day.month


def same_candle(start, local, interval):
    """Whether chart time local falls in the candle that starts at chart time start."""
    if interval == "1d":
        return local // DAY == start // DAY
    if interval == "1mo":
        return month_key(local) == month_key(start)
    step = 7 * DAY if interval == "1wk" else INTERVALS[interval][3]
    return start <= local < start + step


def candle_start(local, interval, previous=None):
    """Where a candle stamped at an odd time belongs. Yahoo stamps its live candle with
    the time of the last trade rather than the start of the candle."""
    if interval == "1wk":  # weeks start on Monday; 1 January 1970 was a Thursday
        days = local // DAY
        return (days - (days + 3) % 7) * DAY
    if interval == "1mo":
        day = local_day(local)
        return day_seconds(day.replace(day=1))
    if interval == "1d":
        return local - local % DAY
    step = INTERVALS[interval][3]
    if previous is not None:
        return previous + (local - previous) // step * step
    return local - local % step


def fold(candle, live, interval):
    """Fold Yahoo's live candle into the candle it belongs to.

    For days and intraday candles the live one repeats the candle so far, so the volume
    is the larger of the two. Weekly and monthly candles stop at the previous day and the
    live one holds today alone, so its volume is added, unless the closes already match.
    """
    _, o, h, l, c, v = live
    if c is None:
        return
    candle[1] = next(x for x in (candle[1], o, c) if x is not None)
    candle[2] = max(x for x in (candle[2], h, c) if x is not None)
    candle[3] = min(x for x in (candle[3], l, c) if x is not None)
    add = interval in ("1wk", "1mo") and candle[4] is not None and candle[4] != c
    candle[4] = c
    candle[5] = (candle[5] or 0) + (v or 0) if add else max(candle[5] or 0, v or 0)


def tidy(value):
    """Yahoo prices are single precision: 8 significant digits keep every real digit."""
    return float(f"{value:.8g}")


def clean(rows, meta, start, end, interval, zone):
    """Yahoo rows (unix time, o, h, l, c, v) -> candles [chart time, o, h, l, c, v] for
    the rows in [start, end). Chart time is the exchange's wall clock written as seconds,
    so 09:30 in New York reads 09:30 on the chart whatever the viewer's time zone.

    Yahoo adds its live candle to every answer, even for a window in the past, so rows
    outside the window are dropped and the live candle is folded into its candle. Daily,
    weekly and monthly candles are stamped at the start of their day, week or month.
    Four-hour candles come from hourly rows: these are cleaned as hourly candles.
    """
    if interval == "4h":
        interval = "1h"
    out = []
    price, when = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    daily = interval in ("1d", "1wk", "1mo")
    # On the latest day Yahoo adds a closing print stamped at the end of the session
    # (16:00 in New York), which older days don't have: it joins the candle before.
    session = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    closing = None
    if session.get("end") and session["end"] - (session.get("start") or 0) <= 20 * 3600:
        closing = (session["end"] + offset(session["end"], zone)) % DAY  # crypto and FX have none
    for stamp, o, h, l, c, v in rows:
        if not start <= stamp < end:
            continue
        local = stamp + offset(stamp, zone)
        candle = [local, o, h, l, c, v]
        if out and (same_candle(out[-1][0], local, interval) or (
                not daily and local % DAY == closing and local // DAY == out[-1][0] // DAY)):
            fold(out[-1], candle, interval)
            continue
        if daily:
            candle[0] = candle_start(local, interval)
        elif stamp == when:  # the live candle, stamped with the time of the last trade
            candle[0] = candle_start(local, interval, out[-1][0] if out else None)
        out.append(candle)
    # Yahoo can leave the close of the latest candle empty for a while: use the last price.
    if out and out[-1][4] is None and price and when and start <= when < end:
        local = when + offset(when, zone)
        if same_candle(out[-1][0], local, interval):
            fold(out[-1], [local, None, None, None, float(price), None], interval)
    return [[int(t), tidy(o), tidy(h), tidy(l), tidy(c), int(v or 0)]
            for t, o, h, l, c, v in out if None not in (o, h, l, c)]


def four_hours(candles):
    """Hourly candles -> four-hour candles, counted from the first candle of each day,
    so a US session splits as 09:30-13:30 and 13:30-16:00, and crypto at 00:00, 04:00..."""
    out, day, anchor = [], None, 0
    for t, o, h, l, c, v in candles:
        if t // DAY != day:
            day, anchor = t // DAY, t
        start = anchor + (t - anchor) // (4 * 3600) * (4 * 3600)
        if out and out[-1][0] == start:
            last = out[-1]
            last[2], last[3], last[4], last[5] = max(last[2], h), min(last[3], l), c, last[5] + v
        else:
            out.append([start, o, h, l, c, v])
    return out


CRYPTO_USD = re.compile(r"^([A-Z0-9]{2,10})-USD$")


def binance_pair(symbol):
    """Yahoo crypto symbol -> Binance pair for one-second candles: BTC-USD -> BTCUSDT."""
    match = CRYPTO_USD.match(symbol)
    return match.group(1) + "USDT" if match else None


def binance_candles(klines, zone):
    """Binance klines -> candles in chart time. Volume is in quote currency (USDT),
    which matches Yahoo's crypto volume in USD."""
    out = []
    for k in klines:
        stamp = int(k[0]) // 1000
        out.append([stamp + offset(stamp, zone), float(k[1]), float(k[2]), float(k[3]), float(k[4]),
                    round(float(k[7]))])
    return out
