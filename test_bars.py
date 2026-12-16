"""Tests for bars.py and the one-second candles in live.py. Run: python -m unittest test_bars"""

import unittest
from collections import deque
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from bars import (DAY, binance_candles, binance_pair, candle_start, clean, four_hours, local_day, offset,
                  window_end)
from live import Stream, add_trade

NY, SYDNEY, UTC = ZoneInfo("America/New_York"), ZoneInfo("Australia/Sydney"), ZoneInfo("UTC")


def unix(*args, zone=NY):
    return int(datetime(*args, tzinfo=zone).timestamp())


def wall(*args):
    """Chart time for an exchange wall-clock time."""
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


# Yahoo's description of a US stock, with the session of 15 Dec 2026 (EST, UTC-5).
US_META = {"exchangeTimezoneName": "America/New_York", "regularMarketPrice": 327.68,
           "regularMarketTime": unix(2026, 12, 15, 16, 0, 1),
           "currentTradingPeriod": {"regular": {"start": unix(2026, 12, 15, 9, 30), "end": unix(2026, 12, 15, 16)}}}
CRYPTO_META = {"exchangeTimezoneName": "UTC", "regularMarketPrice": 44968.75,
               "regularMarketTime": unix(2026, 12, 16, 5, 15, 47, zone=UTC),
               "currentTradingPeriod": {"regular": {"start": unix(2026, 12, 16, zone=UTC),
                                                    "end": unix(2026, 12, 16, 23, 59, zone=UTC)}}}


class Times(unittest.TestCase):
    def test_offset_follows_daylight_saving(self):
        self.assertEqual(offset(unix(2026, 1, 15, 12), NY), -5 * 3600)
        self.assertEqual(offset(unix(2026, 7, 15, 12), NY), -4 * 3600)
        self.assertEqual(offset(unix(2026, 1, 15, 12, zone=SYDNEY), SYDNEY), 11 * 3600)

    def test_offset_before_1970(self):
        self.assertEqual(offset(unix(1950, 1, 3, 12), NY), -5 * 3600)

    def test_window_grid(self):
        # The window holding a day always ends on a date that is a multiple of its length.
        for days in (2, 7, 60, 1460):
            for today in (date(2026, 12, 14), date(2026, 12, 15), date(1999, 3, 1)):
                end = window_end(today, days)
                self.assertEqual(end.toordinal() % days, 0)
                self.assertTrue(end - date.resolution * days <= today < end)

    def test_candle_start(self):
        tuesday = wall(2026, 12, 15, 16, 0, 1)
        self.assertEqual(candle_start(tuesday, "1d"), wall(2026, 12, 15))
        self.assertEqual(candle_start(tuesday, "1wk"), wall(2026, 12, 14))  # Monday
        self.assertEqual(candle_start(tuesday, "1mo"), wall(2026, 12, 1))
        self.assertEqual(candle_start(wall(2026, 12, 15, 10, 31, 40), "1h", wall(2026, 12, 15, 9, 30)),
                         wall(2026, 12, 15, 10, 30))
        self.assertEqual(local_day(wall(2026, 12, 15, 23, 59)), date(2026, 12, 15))


class Clean(unittest.TestCase):
    def test_minutes_in_window_only_with_closing_print_folded(self):
        rows = [
            (unix(2026, 12, 14, 15, 59), 330.0, 330.5, 329.9, 330.2, 9000),   # before the window
            (unix(2026, 12, 15, 15, 58), 328.37, 328.38, 328.06, 328.13, 449972),
            (unix(2026, 12, 15, 15, 59), 328.12, 328.24, 327.63, 327.63, 968348),
            (unix(2026, 12, 15, 16, 0), 327.68, 327.68, 327.68, 327.68, 0),   # closing print
        ]
        out = clean(rows, US_META, unix(2026, 12, 15), unix(2026, 12, 16), "1m", NY)
        self.assertEqual([c[0] for c in out], [wall(2026, 12, 15, 15, 58), wall(2026, 12, 15, 15, 59)])
        self.assertEqual(out[-1][4], 327.68)
        self.assertEqual(out[-1][5], 968348)

    def test_live_candle_in_a_past_window_is_dropped(self):
        rows = [(unix(2026, 11, 17, 9, 30), 352.92, 353.51, 351.86, 352.19, 2790882),
                (US_META["regularMarketTime"], 327.68, 327.68, 327.68, 327.68, 0)]
        out = clean(rows, US_META, unix(2026, 11, 17), unix(2026, 11, 19), "1m", NY)
        self.assertEqual(len(out), 1)

    def test_daily_close_filled_from_last_price(self):
        rows = [(unix(2026, 12, 14, 9, 30), 339.73, 340.46, 331.28, 332.67, 46795800),
                (unix(2026, 12, 15, 9, 30), 332.21, 333.37, 327.63, None, 39657586)]
        out = clean(rows, US_META, unix(2026, 12, 1), unix(2026, 12, 20), "1d", NY)
        self.assertEqual(out[-1], [wall(2026, 12, 15), 332.21, 333.37, 327.63, 327.68, 39657586])
        self.assertEqual(out[0][0], wall(2026, 12, 14))  # stamped at the start of the day

    def test_daily_live_candle_repeats_the_day(self):
        meta = {**US_META, "exchangeTimezoneName": "Australia/Sydney", "currentTradingPeriod": {},
                "regularMarketTime": unix(2026, 12, 16, 15, 55, 51, zone=SYDNEY)}
        rows = [(unix(2026, 12, 16, 10, zone=SYDNEY), 54.80, 55.59, 54.74, None, 4307196),
                (meta["regularMarketTime"], 54.80, 55.59, 54.74, 55.51, 4307196)]
        out = clean(rows, meta, unix(2026, 12, 1, zone=SYDNEY), unix(2026, 12, 20, zone=SYDNEY), "1d", SYDNEY)
        self.assertEqual(out, [[wall(2026, 12, 16), 54.8, 55.59, 54.74, 55.51, 4307196]])

    def test_weekly_live_candle_adds_today(self):
        rows = [(unix(2026, 12, 14), 339.73, 340.46, 331.28, 332.67, 46795800),
                (unix(2026, 12, 15, 16, 0, 1), 332.21, 333.37, 327.63, 327.68, 39657586)]
        out = clean(rows, US_META, unix(2026, 1, 1), unix(2027, 1, 1), "1wk", NY)
        self.assertEqual(out, [[wall(2026, 12, 14), 339.73, 340.46, 327.63, 327.68, 86453386]])

    def test_empty_minute_takes_the_live_candle(self):
        rows = [(unix(2026, 12, 16, 5, 14, zone=UTC), 45003.54, 45003.54, 44954.04, 44959.75, 0),
                (unix(2026, 12, 16, 5, 15, zone=UTC), None, None, None, None, None),
                (CRYPTO_META["regularMarketTime"], 44968.75, 44968.75, 44968.75, 44968.75, 0)]
        out = clean(rows, CRYPTO_META, unix(2026, 12, 16, zone=UTC), unix(2026, 12, 17, zone=UTC), "1m", UTC)
        self.assertEqual([c[0] for c in out], [wall(2026, 12, 16, 5, 14), wall(2026, 12, 16, 5, 15)])
        self.assertEqual(out[-1][1:5], [44968.75] * 4)

    def test_live_candle_snapped_to_its_slot(self):
        meta = {**CRYPTO_META, "regularMarketTime": unix(2026, 12, 16, 5, 16, 30, zone=UTC)}
        rows = [(unix(2026, 12, 16, 5, 14, zone=UTC), 1.0, 1.0, 1.0, 1.0, 0),
                (meta["regularMarketTime"], 2.0, 2.0, 2.0, 2.0, 0)]
        out = clean(rows, meta, unix(2026, 12, 16, zone=UTC), unix(2026, 12, 17, zone=UTC), "1m", UTC)
        self.assertEqual(out[-1][0], wall(2026, 12, 16, 5, 16))

    def test_last_minute_of_a_round_the_clock_day_is_kept(self):
        rows = [(unix(2026, 12, 16, 23, 58, zone=UTC), 1.0, 1.0, 1.0, 1.0, 0),
                (unix(2026, 12, 16, 23, 59, zone=UTC), 2.0, 2.0, 2.0, 2.0, 0)]
        out = clean(rows, CRYPTO_META, unix(2026, 12, 16, zone=UTC), unix(2026, 12, 17, zone=UTC), "1m", UTC)
        self.assertEqual(len(out), 2)

    def test_prices_rounded_to_single_precision_digits(self):
        rows = [(unix(2026, 12, 15, 10), 339.7250061035156, 340.17999267578125, 338.8399963378906,
                 1.0744600296020508, 987107.0)]
        out = clean(rows, US_META, unix(2026, 12, 15), unix(2026, 12, 16), "1m", NY)
        self.assertEqual(out[0][1:], [339.72501, 340.17999, 338.84, 1.07446, 987107])


class FourHours(unittest.TestCase):
    def test_us_session(self):
        hours = [[wall(2026, 12, 15, h, 30), 1.0 + h, 2.0 + h, 0.5, 1.5 + h, 10] for h in range(9, 16)]
        out = four_hours(hours)
        self.assertEqual([c[0] for c in out], [wall(2026, 12, 15, 9, 30), wall(2026, 12, 15, 13, 30)])
        self.assertEqual(out[0], [wall(2026, 12, 15, 9, 30), 10.0, 14.0, 0.5, 13.5, 40])
        self.assertEqual(out[1][5], 30)

    def test_round_the_clock_and_new_day(self):
        hours = [[wall(2026, 12, 15, 23), 1, 1, 1, 1, 1]] + [[wall(2026, 12, 16, h), 1, 1, 1, 1, 1] for h in range(6)]
        out = four_hours(hours)
        self.assertEqual([c[0] for c in out], [wall(2026, 12, 15, 23), wall(2026, 12, 16), wall(2026, 12, 16, 4)])
        self.assertEqual([c[5] for c in out], [1, 4, 2])


class Binance(unittest.TestCase):
    def test_pair(self):
        self.assertEqual(binance_pair("BTC-USD"), "BTCUSDT")
        self.assertIsNone(binance_pair("BTC-AUD"))
        self.assertIsNone(binance_pair("AAPL"))

    def test_candles(self):
        kline = [1797398188000, "45013.53", "45017.14", "45013.53", "45017.14", "0.0797", 1797398188999, "3588.12"]
        self.assertEqual(binance_candles([kline], UTC), [[1797398188, 45013.53, 45017.14, 45013.53, 45017.14, 3588]])


class Seconds(unittest.TestCase):
    def test_add_trade(self):
        candles = deque(maxlen=3)
        add_trade(candles, 100, 10.0, 1)
        add_trade(candles, 100, 12.0, 2)
        add_trade(candles, 100, 9.0, 1)
        add_trade(candles, 101, 11.0, 5)
        add_trade(candles, 100, 13.0, 1)   # late
        self.assertEqual(list(candles), [[100, 10.0, 13.0, 9.0, 9.0, 5], [101, 11.0, 11.0, 11.0, 11.0, 5]])
        for second in (102, 103):
            add_trade(candles, second, 1.0, 1)
        self.assertEqual([c[0] for c in candles], [101, 102, 103])

    def test_stream_candles(self):
        stream = Stream()
        stream.start(["AAPL"])
        for second in range(1000, 2000):
            stream.record("AAPL", 1.0, second, 1)
        stream.record("ZZZZ", 1.0, 5, 1)   # not streamed: not kept
        self.assertNotIn("ZZZZ", stream.seconds)
        rows, older = stream.candles("AAPL")
        self.assertEqual((rows[0][0], rows[-1][0], older), (1100, 1999, True))
        rows, older = stream.candles("AAPL", before=1100)
        self.assertEqual((rows[0][0], rows[-1][0], older), (1000, 1099, False))
        rows, _ = stream.candles("AAPL", since=1997)
        self.assertEqual([r[0] for r in rows], [1997, 1998, 1999])


if __name__ == "__main__":
    unittest.main()
