"""Tests for portfolio.py. Run: python -m unittest test_portfolio"""

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from portfolio import (Book, BookError, clean_lot, close_on, csv_date, money, parse_csv, to_csv,
                       value)

YAHOO_EXPORT = """﻿Symbol,Current Price,Date,Time,Change,Open,High,Low,Volume,Trade Date,Purchase Price,Quantity,Commission,High Limit,Low Limit,Comment
AAPL,189.84,2023/11/10,4:00pm EST,4.92,183.97,186.565,183.53,66133400,20230105,125.07,10,4.95,,,first buy
AAPL,189.84,2023/11/10,4:00pm EST,4.92,183.97,186.565,183.53,66133400,20230610,180.5,5,,,,
MSFT,369.67,2023/11/10,4:00pm EST,8.67,361.49,370.1,361.07,28042100,,,,,,,
BHP.AX,45.1,2023/11/10,4:10pm AEDT,0.2,44.9,45.3,44.8,1000,20220301,48.2,100,19.95,,,
"""


def lot(symbol, quantity, price, day=None, fees=0.0, lot_id=None):
    return {"id": lot_id or f"{symbol}-{day}", **clean_lot(symbol, quantity, price, day, fees)}


def quote(last, chg, currency, name=""):
    return {"last": last, "chg": chg, "pct": chg / (last - chg) * 100, "date": "2024-06-03",
            "currency": currency, "name": name}


class Money(unittest.TestCase):
    def test_minor_units(self):
        self.assertEqual(money("GBp"), ("GBP", 100))
        self.assertEqual(money("ZAc"), ("ZAR", 100))
        self.assertEqual(money("GBP"), ("GBP", 1))
        self.assertEqual(money("usd"), ("USD", 1))


class CleanLot(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(clean_lot(" bhp.ax ", "100", 45.5, "2024-03-15", None, " note "),
                         {"symbol": "BHP.AX", "quantity": 100.0, "price": 45.5, "date": "2024-03-15",
                          "fees": 0.0, "note": "note"})

    def test_rejects(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        for args in [("", 1, 1), ("BAD SYMBOL", 1, 1), ("AAPL", 0, 1), ("AAPL", -1, 1), ("AAPL", 1, None),
                     ("AAPL", 1, -1), ("AAPL", float("nan"), 1), ("AAPL", float("inf"), 1),
                     ("AAPL", 1, 1, "15/03/2024"), ("AAPL", 1, 1, tomorrow), ("AAPL", 1, 1, None, -5)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                clean_lot(*args)

    def test_free_shares_allowed(self):
        self.assertEqual(clean_lot("AAPL", 1, 0)["price"], 0)


class Csv(unittest.TestCase):
    def test_yahoo_export(self):
        lots, skipped, warnings = parse_csv(YAHOO_EXPORT)
        self.assertEqual([(lot["symbol"], lot["quantity"], lot["price"], lot["date"], lot["fees"]) for lot in lots], [
            ("AAPL", 10, 125.07, "2023-01-05", 4.95), ("AAPL", 5, 180.5, "2023-06-10", 0),
            ("BHP.AX", 100, 48.2, "2022-03-01", 19.95)])
        self.assertEqual(lots[0]["note"], "first buy")
        self.assertEqual([(s["line"], s["symbol"]) for s in skipped], [(4, "MSFT")])
        self.assertEqual(warnings, [])

    def test_other_layouts(self):
        text = "Ticker;Units;Avg Cost ($);Purchase Date;Brokerage\n" \
               "cba.ax;50;\"$1,234.50\";15/03/2024;$9.95\n" \
               "VAS.AX;10;95;03/25/2023;\n" \
               "NAB.AX;20;30;31 Jan 2024;\n" \
               "WES.AX;5;60;not a date;\n" \
               "TOO LONG SYMBOL;1;1;;\n"
        lots, skipped, warnings = parse_csv(text)
        self.assertEqual([(lot["symbol"], lot["price"], lot["date"], lot["fees"]) for lot in lots], [
            ("CBA.AX", 1234.5, "2024-03-15", 9.95), ("VAS.AX", 95, "2023-03-25", 0),
            ("NAB.AX", 30, "2024-01-31", 0), ("WES.AX", 60, None, 0)])
        self.assertEqual([w["symbol"] for w in warnings], ["WES.AX"])
        self.assertEqual([s["symbol"] for s in skipped], ["TOO LONG SYMBOL"])

    def test_missing_columns(self):
        with self.assertRaisesRegex(ValueError, "Quantity"):
            parse_csv("Symbol,Price\nAAPL,1\n")
        with self.assertRaises(ValueError):
            parse_csv("   \n")

    def test_dates(self):
        self.assertEqual(csv_date("20240315"), "2024-03-15")
        self.assertEqual(csv_date("2024/3/5"), "2024-03-05")
        self.assertEqual(csv_date("05/03/2024"), "2024-03-05")  # day first
        self.assertEqual(csv_date("03/25/2024"), "2024-03-25")  # month first when it can only be that
        self.assertIsNone(csv_date(""))

    def test_transaction_types(self):
        rows, skipped, warnings = parse_csv(
            "Symbol,Trade Date,Purchase Price,Quantity,Commission,Transaction Type\n"
            "GME,20240701,21.25,67,1,SELL\n"
            "GME,20240611,28.77,67,,BUY\n"
            "GME,20240612,5,1,,\n"
            "GME,20240613,5,-2,,Sold\n"
            "GME,,21,1,,SELL\n"
            "GME,20240614,21,1,,DIVIDEND\n")
        self.assertEqual([(r.get("kind", "buy"), r["quantity"]) for r in rows],
                         [("sell", 67), ("buy", 67), ("buy", 1), ("sell", 2)])
        self.assertEqual((rows[0]["date"], rows[0]["price"], rows[0]["fees"]), ("2024-07-01", 21.25, 1))
        self.assertEqual([s["line"] for s in skipped], [6, 7])
        self.assertIn("date is required", skipped[0]["reason"])
        self.assertIn("DIVIDEND", skipped[1]["reason"])
        self.assertEqual(warnings, [])

    def test_round_trip(self):
        lots = [lot("BTC-USD", 0.00012345, 65000.5, "2024-01-02", 1.5), lot("VOD.L", 1000, 71.32)]
        again, skipped, warnings = parse_csv(to_csv(lots))
        strip = lambda items: [{k: v for k, v in item.items() if k != "id"} for item in items]
        self.assertEqual(strip(again), strip(lots))
        self.assertEqual((skipped, warnings), ([], []))


class CloseOn(unittest.TestCase):
    series = [("2024-03-14", 1.50), ("2024-03-15", 1.52), ("2024-03-18", 1.53)]

    def test_lookup(self):
        self.assertEqual(close_on(self.series, "2024-03-15"), 1.52)
        self.assertEqual(close_on(self.series, "2024-03-17"), 1.52)  # weekend: Friday's close
        self.assertIsNone(close_on(self.series, "2024-03-30"))  # stale
        self.assertIsNone(close_on(self.series, "2020-01-01"))  # no future closes
        self.assertIsNone(close_on([], "2024-03-15"))


class Value(unittest.TestCase):
    def setUp(self):
        self.lots = [
            lot("BHP.AX", 6, 40, "2023-01-01", 10, "b1"), lot("BHP.AX", 4, 40, None, 0, "b2"),
            lot("AAPL", 5, 100, "2022-06-01", 0, "a1"),
            lot("VOD.L", 100, 100, None, 0, "v1"),
            lot("NOPE", 1, 1, None, 0, "n1"),
        ]
        self.quotes = {"BHP.AX": quote(45, 1, "AUD", "BHP Group"), "AAPL": quote(120, 2, "USD", "Apple"),
                       "VOD.L": quote(120, -5, "GBp", "Vodafone")}
        self.fx_now = {"AUD": 1.0, "USD": 1.5, "GBP": 2.0}
        self.result = value(self.lots, self.quotes, self.fx_now, {"a1": 1.4}, "AUD")
        self.by = {h["symbol"]: h for h in self.result["holdings"]}

    def test_home_currency_lots_combine(self):
        h = self.by["BHP.AX"]
        self.assertEqual((h["quantity"], h["cost"], h["value"]), (10, 410, 450))
        self.assertAlmostEqual(h["avg_cost"], 41)
        self.assertAlmostEqual(h["pnl_base"], 40)
        self.assertAlmostEqual(h["pnl_pct_base"], 40 / 410 * 100)
        self.assertAlmostEqual(h["day_base"], 10)
        self.assertEqual([lot["id"] for lot in h["lots"]], ["b1", "b2"])  # dated first
        self.assertAlmostEqual(h["lots"][0]["pnl_base"], 6 * 45 - 250)

    def test_foreign_currency_counts_the_exchange_rate_move(self):
        h = self.by["AAPL"]
        self.assertAlmostEqual(h["pnl"], 100)  # in US dollars
        self.assertAlmostEqual(h["cost_base"], 500 * 1.4)
        self.assertAlmostEqual(h["value_base"], 600 * 1.5)
        self.assertAlmostEqual(h["pnl_base"], 200)
        self.assertAlmostEqual(h["fx_effect"], 500 * 0.1)  # the rest, 150, is the price move
        self.assertAlmostEqual(h["day_base"], 5 * 2 * 1.5)

    def test_pence_are_converted(self):
        h = self.by["VOD.L"]
        self.assertEqual(h["iso"], "GBP")
        self.assertIsNone(h["cost_base"])  # undated, so no historical FX
        self.assertAlmostEqual(h["value_base"], 240)
        self.assertIsNone(h["fx_effect"])
        self.assertIsNone(h["pnl_base"])
        self.assertEqual(h["pnl"], 2000)
        self.assertAlmostEqual(h["day_base"], -10)

    def test_totals_leave_out_unpriced(self):
        t = self.result["totals"]
        self.assertEqual(t["unpriced"], ["NOPE"])
        self.assertAlmostEqual(t["value"], 450 + 900 + 240)
        self.assertIsNone(t["cost"])
        self.assertIsNone(t["pnl"])
        self.assertIsNone(t["pnl_pct"])
        self.assertAlmostEqual(t["day"], 10 + 15 - 10)
        self.assertAlmostEqual(t["day_pct"], 15 / (1590 - 15) * 100)
        self.assertTrue(t["foreign"])
        self.assertAlmostEqual(sum(h["weight"] for h in self.result["holdings"] if h["priced"]), 100)
        self.assertEqual(self.result["holdings"][-1]["symbol"], "NOPE")
        self.assertIsNone(self.by["NOPE"]["value_base"])

    def test_currency_split(self):
        self.assertEqual([(c["currency"], round(c["value"])) for c in self.result["currencies"]],
                         [("USD", 900), ("AUD", 450), ("GBP", 240)])

    def test_missing_rate_leaves_holding_unpriced(self):
        result = value(self.lots, self.quotes, {"AUD": 1.0}, {}, "AUD")
        self.assertEqual(result["totals"]["unpriced"], ["AAPL", "NOPE", "VOD.L"])
        self.assertAlmostEqual(result["totals"]["value"], 450)

    def test_empty(self):
        result = value([], {}, {}, {}, "AUD")
        self.assertEqual(result["holdings"], [])
        self.assertEqual(result["totals"]["value"], 0)
        self.assertIsNone(result["totals"]["pnl_pct"])


class Storage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "portfolio.json"
        self.book = Book(self.path)

    def tearDown(self):
        self.dir.cleanup()

    def test_add_update_delete(self):
        self.assertEqual(self.book.lots(), [])
        added = self.book.add([clean_lot("AAPL", 1, 100), clean_lot("MSFT", 2, 200)])
        self.assertEqual(len(self.book.lots()), 2)
        self.book.update(added[0]["id"], clean_lot("AAPL", 3, 90))
        self.assertEqual(self.book.lots()[0]["quantity"], 3)
        self.book.delete(added[1]["id"])
        self.assertEqual([lot["symbol"] for lot in self.book.lots()], ["AAPL"])
        self.assertTrue(self.path.with_name("portfolio.json.bak").exists())
        with self.assertRaises(KeyError):
            self.book.delete("missing")

    def test_replace(self):
        self.book.add([clean_lot("AAPL", 1, 100)])
        self.book.add([clean_lot("CBA.AX", 1, 100)], replace=True)
        self.assertEqual([lot["symbol"] for lot in self.book.lots()], ["CBA.AX"])

    def test_corrupt_file_is_left_alone(self):
        self.path.write_text("{not json")
        with self.assertRaises(BookError):
            self.book.lots()
        with self.assertRaises(BookError):
            self.book.add([clean_lot("AAPL", 1, 100)], replace=True)
        self.assertEqual(self.path.read_text(), "{not json")

    def test_hand_edited_file_gets_ids(self):
        self.path.write_text(json.dumps({"lots": [{"symbol": "aapl", "quantity": 1, "price": 5}]}))
        lots = self.book.lots()
        self.assertEqual((lots[0]["id"], lots[0]["symbol"], lots[0]["fees"]), ("lot0", "AAPL", 0))
        self.book.delete("lot0")
        self.assertEqual(self.book.lots(), [])


if __name__ == "__main__":
    unittest.main()
