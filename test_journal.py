"""Synthetic accounting, storage and offline HTTP checks for Portfolio."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import journal
import server
from portfolio import Book, BookError, clean_event, clean_lot, parse_csv
from test_portfolio import quote

START, MID, END = "2024-01-01", "2024-01-06", "2024-01-11"


def trade(kind="buy", quantity=10, price=10, day=START, fees=0):
    return {"kind": kind, **clean_lot("SYN", quantity, price, day, fees)}


def cash(kind, amount, day=START, currency="AUD"):
    return clean_event(kind, day, symbol="SYN", amount=amount, currency=currency)


def report(*entries, currency="AUD", history=None, now=1.5):
    rows = [{"id": str(i), **e} for i, e in enumerate(entries)]
    return journal.replay(rows, {"SYN": quote(20, 1, currency)}, {"AUD": 1, "USD": now},
                          {"USD": history}, "AUD", END)


class Accounting(unittest.TestCase):
    def test_partial_sale_across_lots_then_rebuy(self):
        r = report(trade(fees=10), trade(quantity=5, price=14, fees=5),
                   trade("sell", 12, 20, MID, fees=3), trade(quantity=2, price=19, day=END))
        sale = r["journal"][2]
        self.assertEqual(sale["basis_base"], 110 + 30)
        self.assertEqual(sale["realized_base"], 237 - 140)
        self.assertEqual([(l["quantity"], l["fees"]) for l in r["holdings"][0]["lots"]], [(3, 3), (2, 0)])
        self.assertEqual(r["totals"]["pnl"], 100 - 83)
        self.assertEqual(r["totals"]["net"], 185)  # proceeds fund the later buy
        self.assertEqual(r["totals"]["cash"], 237 - 38)
        self.assertEqual(r["totals"]["gain"], 97 + 17)

    def test_same_day_funding_and_partial_shortfall(self):
        r = report(trade(), cash("deposit", 75), cash("distribution", 5))
        self.assertEqual(r["journal"][-1]["external"], 20)
        self.assertEqual(r["totals"]["net"], 95)
        self.assertEqual(r["totals"]["gain"], 105)
        self.assertEqual(r["warnings"], [])

    def test_benchmark_cannot_borrow_for_a_withdrawal(self):
        r = report(cash("deposit", 100), cash("withdrawal", 90, MID))
        with self.assertRaisesRegex(ValueError, "Withdrawal exceeds"):
            journal.compare(r, "TEST", "AUD", [(START, 100), (MID, 50), (END, 50)], [], 1)
        self.assertEqual(r["performance"]["return_pct"], 0)

    def test_fractional_close_and_oversell(self):
        trades = [trade(quantity=.3), trade("sell", .1), trade("sell", .2)]
        self.assertEqual(report(*trades)["holdings"], [])
        with self.assertRaisesRegex(ValueError, "exceeds"):
            report(*trades, trade("sell", .00001))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            report(trade(day=MID), trade("sell", day=START))

    def test_flow_matched_dietz(self):
        r = report(cash("deposit", 200), trade(), cash("deposit", 100, MID),
                   cash("distribution", 12, MID), cash("fee", 2, MID), cash("withdrawal", 50, END))
        t, p = r["totals"], r["performance"]
        self.assertEqual((t["net"], t["income"], t["fees"], t["cash"], t["nav"]), (250, 12, 2, 160, 360))
        self.assertEqual(p["capital"], 250)  # 200 + half of 100 - zero times 50
        self.assertAlmostEqual(p["return_pct"], 44)
        journal.compare(r, "TEST", "AUD", [(START, 100), (MID, 125), (END, 150)], [], 1)
        self.assertAlmostEqual(p["benchmark_pct"], (2.8 * 150 - 50 - 250) / 250 * 100)
        self.assertAlmostEqual(p["excess_pp"], -4)

    def test_foreign_benchmark_missing_or_estimated_history(self):
        r = report(cash("deposit", 100))
        with self.assertRaisesRegex(ValueError, "Missing"):
            journal.compare(r, "TEST", "USD", [(START, 100), (END, 100)], [(END, 2)], 2)
        journal.compare(r, "TEST", "USD", [(START, 100), (END, 100)], [("2023-12-31", 1.25)], 1.5)
        self.assertTrue(r["performance"]["estimated"])
        self.assertAlmostEqual(r["performance"]["excess_pp"], -20)

    def test_incomplete_or_nonpositive_funding(self):
        for r in [report(trade(day=None)), report(cash("withdrawal", 50)), report(trade(day=END)),
                  report(cash("deposit", 1), cash("withdrawal", 2, MID)), report(trade(price=0))]:
            self.assertIsNone(r["performance"]["return_pct"])
            self.assertTrue(r["warnings"])

    def test_historical_fx_for_sale_and_remaining_lot(self):
        r = report(trade(), trade("sell", 4, 15, MID, fees=2), currency="USD",
                   history=[(START, 1.2), ("2024-01-05", 1.4)])
        t, sale = r["totals"], r["journal"][1]
        self.assertEqual(sale["fx_date"], "2024-01-05")
        self.assertEqual(r["warnings"], [])
        self.assertAlmostEqual(t["realized"], 58 * 1.4 - 40 * 1.2)
        self.assertAlmostEqual(t["pnl"], 120 * 1.5 - 60 * 1.2)
        self.assertAlmostEqual(t["cash"], 58 * 1.5)
        self.assertAlmostEqual(t["gain"], 178 * 1.5 - 100 * 1.2)

    def test_no_historical_fx_does_not_erase_market_value_or_native_gain(self):
        r = report(trade(), trade("sell", 4, 15, MID), currency="USD", history=[(MID, 1.4)])
        t = r["totals"]
        self.assertEqual(t["nav"], 180 * 1.5)
        self.assertEqual(r["journal"][1]["realized"], 20)
        for key in ("cost", "pnl", "realized", "gain", "fx_effect", "net"):
            self.assertIsNone(t[key])
        self.assertIsNone(r["performance"]["return_pct"])
        self.assertTrue(any("Missing historical" in w for w in r["warnings"]))

    def test_missing_fx_on_distribution_or_sale(self):
        r = report(trade(), trade("sell", day=END), cash("distribution", 2, END, "USD"),
                   currency="USD", history=[(START, 1.2)])
        self.assertEqual(r["holdings"], [])
        self.assertEqual(r["totals"]["nav"], 153)
        self.assertIsNone(r["totals"]["income"])
        self.assertIsNone(r["totals"]["realized"])
        self.assertIsNone(r["performance"]["return_pct"])

    def test_separate_wallets_and_pence(self):
        r = report(cash("deposit", 200), trade(price=100, fees=50), trade("sell", 2, 120, MID, 10),
                   currency="GBp")
        self.assertEqual(r["journal"][1]["external"], 10.5)
        self.assertEqual(r["journal"][2]["balance"], 2.3)
        self.assertEqual(r["cash"][0]["amount"], 200)
        self.assertIsNone(r["totals"]["nav"])

    def test_invalid_inputs(self):
        for entry in [("fee", 0), ("deposit", -1), ("unknown", 1), ("withdrawal", float("inf"))]:
            with self.assertRaises(ValueError):
                cash(*entry)
        with self.assertRaises(ValueError):
            clean_event("distribution", START, amount=3, currency="AUD")


class JournalAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "portfolio.json"
        self.book = Book(self.path)
        self.enterContext(patch.object(server, "book", self.book))
        self.enterContext(patch.dict(server.cache, clear=True))
        self.client = self.enterContext(TestClient(server.app, base_url="http://localhost"))
        self.quote = self.enterContext(patch("server.quote", return_value={
            **quote(20, 1, "AUD"), "date": date.today().isoformat()}))
        self.closes = self.enterContext(patch("server.daily_closes", side_effect=LookupError))

    def test_legacy_read_then_sale_and_guarded_mutations(self):
        original = json.dumps({"version": 1, "lots": [{"symbol": "SYN", "quantity": 5, "price": 2, "fees": 5}]})
        self.path.write_text(original)
        self.assertEqual(self.client.get("/api/portfolio").json()["totals"]["cost"], 15)
        self.assertEqual(self.path.read_text(), original)
        sale = trade("sell", 3, 4, MID)
        event = self.client.post("/api/portfolio/events", json=sale).json()
        self.assertEqual(self.path.with_suffix(".json.bak").read_text(), original)
        persisted = self.path.read_text()
        self.assertEqual(json.loads(persisted)["lots"][0]["quantity"], 5)
        r = self.client.get("/api/portfolio").json()
        self.assertEqual(r["totals"]["realized"], 3)
        self.assertIsNone(r["performance"]["return_pct"])
        exported, _, _ = parse_csv(self.client.get("/api/portfolio/export").text)
        self.assertEqual((exported[0]["quantity"], exported[0]["fees"]), (2, 2))
        self.assertEqual(self.client.delete("/api/portfolio/lots/lot0").status_code, 400)
        self.assertEqual(self.client.put("/api/portfolio/lots/lot0", json=trade(quantity=1)).status_code, 400)
        self.assertEqual(self.client.post("/api/portfolio/import", json={
            "csv": "symbol,quantity,price\nSYN,10,2", "replace": True}).status_code, 400)
        self.assertEqual(self.path.read_text(), persisted)
        url = "/api/portfolio/events/" + event["id"]
        self.assertEqual(self.client.put(url, json={**sale, "quantity": 5}).status_code, 200)
        self.assertEqual(self.book.lots(), [])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(self.book.lots()[0]["quantity"], 5)

    def test_corrupt_events_fail_closed(self):
        for contents in [{"lots": [], "events": {}}, {"version": 3, "lots": []},
                         {"lots": [], "events": [{"id": "x", **trade("sell")}]}]:
            self.path.write_text(json.dumps(contents))
            with self.assertRaises(BookError):
                self.book.add([clean_lot("SYN", 1, 2)])
            self.assertEqual(json.loads(self.path.read_text()), contents)

    def test_missing_benchmark_retains_portfolio_return(self):
        self.client.post("/api/portfolio/lots", json=trade())
        r = self.client.get("/api/portfolio").json()
        self.assertAlmostEqual(r["performance"]["return_pct"], 100)
        self.assertIn("history", r["performance"]["error"])

    def test_fx_fetch_failure_never_uses_spot_for_cost(self):
        self.quote.return_value.update(currency="USD")
        self.client.post("/api/portfolio/lots", json=trade())
        r = self.client.get("/api/portfolio").json()
        self.assertIsNone(r["totals"]["cost"])
        self.assertIsNone(r["performance"]["return_pct"])
        self.assertGreater(r["totals"]["value"], 0)
        self.assertTrue(any("FX history" in s for s in r["errors"]))

    def test_stale_quote_hides_return_and_comparison(self):
        self.quote.return_value.update(date="2000-01-01")
        self.client.post("/api/portfolio/lots", json=trade())
        r = self.client.get("/api/portfolio").json()
        self.assertIsNone(r["performance"]["return_pct"])
        self.assertTrue(any("7 days" in s for s in r["errors"]))
        self.closes.assert_not_called()

    def test_unknown_currency_on_closed_symbol_blocks_cash_and_realized_gain(self):
        self.quote.side_effect = LookupError
        self.client.post("/api/portfolio/lots", json=trade())
        self.client.post("/api/portfolio/events", json=trade("sell", day=MID))
        r = self.client.get("/api/portfolio").json()
        self.assertIsNone(r["totals"]["nav"])
        self.assertIsNone(r["totals"]["realized"])
        self.assertIsNone(r["performance"]["return_pct"])
        self.assertTrue(any("Unknown quote currency" in s for s in r["errors"]))

    def test_import_sells(self):
        def send(rows, replace=False):
            head = "Symbol,Trade Date,Purchase Price,Quantity,Transaction Type\n"
            return self.client.post("/api/portfolio/import", json={"csv": head + rows, "replace": replace})

        # The delisted pair has no quote, but its symbol still names the currency.
        self.quote.side_effect = lambda s: {**quote(20, 1, "AUD"), "date": date.today().isoformat()} \
            if s == "SYN" else (_ for _ in ()).throw(LookupError())
        trades = ("GONE-AUD,20240301,1,10,SELL\nGONE-AUD,20240201,3,10,BUY\n"
                  "SYN,20240301,12,2,SELL\nSYN,20240201,10,5,BUY\n")
        r = send(trades).json()
        self.assertEqual((r["added"], r["sells"], r["skipped"]), (4, 2, []))
        r = self.client.get("/api/portfolio").json()
        self.assertEqual([(h["symbol"], h["quantity"]) for h in r["holdings"]], [("SYN", 3)])
        self.assertEqual(r["totals"]["realized"], -16)
        self.assertEqual((r["totals"]["cash"], r["totals"]["nav"]), (34, 94))
        self.assertFalse(any("Unknown quote currency" in e for e in r["errors"]))

        before = self.path.read_text()
        self.assertEqual(send("SYN,20240401,12,4,SELL\n").status_code, 400)  # more than held
        self.assertEqual(send("SYN,20240201,10,5,BUY\n", True).status_code, 400)  # would erase sales
        self.assertEqual(self.path.read_text(), before)
        self.assertTrue(send(trades, True).json()["replaced"])
        self.assertEqual(self.book.lots()[0]["quantity"], 3)
        self.client.post("/api/portfolio/events", json={
            "kind": "deposit", "date": "2024-01-01", "currency": "AUD", "amount": 5})
        self.assertEqual(send(trades, True).status_code, 400)

    def test_pair_currency_is_not_guessed_for_share_classes(self):
        self.assertEqual(journal.units({"symbol": "TIA22861-USD"}, {}), ("USD", 1))
        for symbol in ("BRK-B", "XYZ-WTA", "GME"):
            self.assertEqual(journal.units({"symbol": symbol}, {}), ("", 1))

    def test_history_independent_of_spot(self):
        self.quote.side_effect = LookupError
        self.closes.side_effect = [LookupError, [(START, 0.5)]]
        self.client.post("/api/portfolio/events", json=cash("deposit", 100, currency="USD"))
        r = self.client.get("/api/portfolio").json()
        self.assertEqual(r["totals"]["net"], 200)
        self.assertIsNone(r["totals"]["nav"])
        self.assertIsNone(r["performance"]["return_pct"])


if __name__ == "__main__":
    unittest.main()
