"""Offline look-through checks using synthetic holdings, reports and prices."""

import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import openpyxl
from fastapi.testclient import TestClient

import exposure
import funds
import sectors
import server
from funds import Position, Report
from portfolio import Book, clean_lot
from test_portfolio import quote

TODAY = date(2026, 1, 20)


def holding(symbol, weight, instrument="ETF"):
    return {"symbol": symbol, "weight": weight, "instrument": instrument}


def report(*rows):
    return Report("Test", TODAY, list(rows))


class CalculationTests(unittest.TestCase):
    def test_overlapping_funds_and_direct_shares(self):
        a = Position("ABC", "One", 25, "Financials", "United States")
        b = Position("ABC.AX", "Two", 75, "Industrials", "Australia")
        r = exposure.aggregate([holding("SPY", 40), holding("VOO", 30), holding("ABC", 10, "EQUITY"),
                                holding("NOPE", 20), holding("QQQ", None)],
                               {"SPY": report(a, b), "VOO": report(Position("ABC", "One", 100))})
        first, second = r["positions"]
        self.assertEqual(first["via"], {"SPY": 10, "VOO": 30, "Direct": 10})
        self.assertEqual(first["weight"], 50)
        self.assertEqual(second["weight"], 30)
        self.assertEqual(r["groups"]["country"], {"United States": 50, "Australia": 30})
        self.assertEqual(r["groups"]["sector"], {"Financials": 50, "Industrials": 30})
        self.assertEqual(r["covered"], 80)
        self.assertEqual(r["overlap"], 50)
        self.assertIn("Unsupported", r["sources"][3]["issue"])
        self.assertIsNone(r["sources"][4]["weight"])

    def test_nested_weights_and_unresolved_sleeve(self):
        child = report(Position("ABC", "One", 90))
        parent = report(Position("VAS.AX", "Fund", 40, nested=True),
                        Position("VANAUST", "Other fund", 50, nested=True),
                        Position("VAF.AX", "Bonds", 10, nested=True))
        r = exposure.aggregate([holding("VDHG.AX", 50), holding("OTHER", 50)],
                               {"VDHG.AX": parent, "VAS.AX": child, "VANAUST": child})
        self.assertEqual(r["positions"][0]["via"], {"VDHG.AX": 40.5})
        self.assertEqual(r["covered"], 40.5)
        self.assertEqual(r["overlap"], 0)  # one top-level position
        self.assertEqual(r["sources"][0]["children"][2]["issue"], "No equity breakdown")

    def test_cyclic_and_deeper_funds_remain_unresolved(self):
        root = report(Position("DHHF.AX", "Self", 5, nested=True), Position("VDHG.AX", "Other", 95, nested=True))
        child = report(Position("DHHF.AX", "Cycle", 100, nested=True))
        r = exposure.aggregate([holding("DHHF.AX", 100)], {"DHHF.AX": root, "VDHG.AX": child})
        self.assertEqual(r["covered"], 0)
        self.assertEqual(r["positions"], [])

    @patch("funds.load")
    def test_direct_equities_can_use_reference_labels(self, load):
        load.return_value = report(Position("ABC.AX", "ABC", 2, "Materials", "Australia"))
        r = exposure.analyze([holding("ABC.AX", 100)], {"ABC.AX": {"instrument": "EQUITY"}})
        load.assert_called_once_with("A200.AX")
        self.assertEqual(r["groups"]["sector"], {"Materials": 100})
        self.assertEqual(r["references"][0]["symbol"], "A200.AX")

    def test_partial_failure_and_missing_reference_never_change_weights(self):
        snapshot = [holding("SPY", 75), holding("VOO", 25)]
        reports = {"SPY": report(Position("ABC", "One", 98)), "VOO": "Issuer data unavailable",
                   "IVV": report(Position("ABC", "One", 80, "Energy", "United States"),
                                 Position("XYZ", "Other", 20))}
        r = exposure.aggregate(snapshot, reports, ["IVV"])
        self.assertEqual(r["covered"], 73.5)
        self.assertEqual(r["groups"]["sector"], {"Energy": 73.5})
        self.assertEqual(len(r["positions"]), 1)
        reports["IVV"] = "No feed"
        missing = exposure.aggregate(snapshot, reports, ["IVV"])
        self.assertEqual(missing["covered"], 73.5)
        self.assertFalse(missing["groups"]["sector"])

    @patch("funds.load")
    def test_only_known_nested_symbols_are_fetched_once(self, load):
        load.side_effect = lambda s: (report(Position("A200.AX", "Domestic", 80, nested=True),
                                             Position("OTHER", "Unsupported", 20, nested=True))
                                      if s == "DHHF.AX" else report(Position("B.AX", "B", 100)))
        result = exposure.analyze([holding("DHHF.AX", 50), holding("A200.AX", 30), holding("UNKNOWN", 20)], {})
        self.assertCountEqual([c.args[0] for c in load.call_args_list], ["DHHF.AX", "A200.AX"])
        self.assertEqual(result["overlap"], 70)

    def test_endpoint_is_opt_in_and_uses_open_weights(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server, "book", Book(Path(tmp) / "book.json")), \
                patch.dict(server.cache, clear=True), patch("funds.load") as load, \
                patch("server.quote", return_value={**quote(100, 1, "AUD"), "instrument": "EQUITY"}), \
                TestClient(server.app, base_url="http://localhost") as client:
            server.book.add([clean_lot("ABC.AX", 1, 80), clean_lot("VAS.AX", 3, 90)])
            load.return_value = report(Position("ABC.AX", "A", 20), Position("B.AX", "B", 80))
            self.assertNotIn("exposure", client.get("/api/portfolio").json())
            load.assert_not_called()
            r = client.get("/api/portfolio?lookthrough=true").json()["exposure"]
            self.assertEqual(r["covered"], 100)
            self.assertEqual(r["overlap"], 40)
            self.assertEqual(r["positions"][1]["via"], {"Direct": 25, "VAS.AX": 15})


class IssuerTests(unittest.TestCase):
    def test_report_age_weight_and_unit_guards(self):
        for source, age, weight, valid in [("Vanguard", 62, 95, True), ("Vanguard", 63, 95, False),
                                           ("Other", 7, 100.01, True), ("Other", 8, 100, False),
                                           ("Other", -1, 99, False), ("Other", 0, 0.99, False),
                                           ("Other", 0, float("nan"), False), ("Other", 0, 103, False)]:
            with self.subTest(source=source, age=age, weight=weight):
                r = Report(source, TODAY - timedelta(days=age), [Position(s, s, weight/2) for s in "AB"])
                self.assertEqual(not funds.validate(r, TODAY), valid)

    def test_betashares_ticker_and_cash_filter(self):
        csv = b"""Fund ASX Code,A200
Date,2026-01-19
Ticker,Name,Asset Class,Sector,Country,Currency,Weight (%)
ABC AT,Synthetic,Equities,Healthcare,Australia,AUD,99
AUD,Cash,Cash,,,AUD,1"""
        r = funds.csv_report("A200.AX", csv)
        self.assertEqual(r.positions, [Position("ABC.AX", "Synthetic", 99, "Health Care", "Australia")])
        with self.assertRaises(ValueError):
            funds.csv_report("NDQ.AX", csv)
        nested = funds.csv_report("DHHF.AX", b"""Fund ASX Code,DHHF
Date,2026-01-19
Ticker,Name,Currency,Weight (%)
A200 AT,Fund,AUD,30
VTI UP,Fund,USD,70""")
        self.assertEqual([(p.symbol, p.nested) for p in nested.positions], [("A200.AX", True), ("VTI", True)])

    def test_ishares_wrapper_only_uses_underlying_table(self):
        header = b"Fund Holdings as of,19-Jan-2026\nTicker,Name,Asset Class,Weight (%),Sector,Location\n"
        wrapper = header + b"IVV,Wrapper,Equity,100,Financials,United States\n"
        with self.assertRaises(ValueError):
            funds.csv_report("IVV.AX", wrapper)
        r = funds.csv_report("IVV.AX", wrapper + header + b"ABC B,One,Equity,99,Communication,United States\n")
        self.assertEqual(r.positions, [Position("ABC-B", "One", 99, "Communication Services", "United States")])

    def test_vanguard_listing_and_fund_classes(self):
        row = dict(ticker="ABC/B", name="One", countryCode="US", sectorName="Banks", marketValPercent=99,
                   effectiveDate="2026-01-01")
        r = funds.vanguard("VOO", {"data": [row]})
        self.assertEqual(r.positions[0].symbol, funds.bloomberg("ABC/B UN"))
        self.assertEqual(r.positions[0].sector, "Financials")
        nested = funds.vanguard("VDHG.AX", {"data": [{**row, "ticker": "VAS"}]})
        self.assertEqual(nested.positions[0].symbol, "VAS.AX")
        self.assertTrue(nested.positions[0].nested)
        with self.assertRaises(ValueError):
            funds.vanguard("VOO", {"data": [row, {**row, "effectiveDate": "2026-01-02"}]})

    def test_qqq_rejects_preview_and_skips_derivatives(self):
        data = {"cusip": "QQQ", "effectiveDate": "2026-01-19", "totalNumberOfHoldings": 2,
                "holdings": [{"ticker": "XYZ", "securityTypeCode": "COM", "issuerName": "X",
                              "percentageOfTotalNetAssets": 99}]}
        with self.assertRaises(ValueError):
            funds.invesco(data)
        data["holdings"].append({"securityTypeCode": "IFUT"})
        self.assertEqual(len(funds.invesco(data).positions), 1)

    def test_qual_workbook(self):
        book = openpyxl.Workbook()
        book.active.append(["All Fund Holdings as at 19/01/2026"])
        book.active.append([])
        book.active.append(["Number", "Security name", "Ticker", "Shares", "Market Value", "% of Net Assets"])
        book.active.append([1, "Synthetic", "XYZ US", "1", "50", "98.31%"])
        buf = io.BytesIO()
        book.save(buf)
        self.assertEqual(funds.vaneck(buf.getvalue()).positions, [Position("XYZ", "Synthetic", 98.31)])

    def test_international_spdr_symbols_do_not_collide(self):
        rows = [("Ticker Symbol:", "SPEM"), ("Holdings:", "As of 19-Jan-2026"),
                ("Name", "Ticker", "Identifier", "SEDOL", "Weight"),
                ("A", "123", "", "0000001", 50), ("B", "123", "", "0000002", 49), ("Cash", "-", "", "-", 1)]
        self.assertEqual([s["symbol"] for s in sectors.parse_holdings(rows, "SPEM")[1]],
                         ["SEDOL:0000001", "SEDOL:0000002"])

    @patch.dict(funds._cache, clear=True)
    @patch("funds.download")
    def test_failures_and_successes_are_cached(self, download):
        download.side_effect = [TimeoutError, Report("Test", date.today(), [Position("ABC", "One", 99)])]
        for _ in range(2):
            self.assertEqual(funds.load("QQQ"), "Issuer data unavailable")
            self.assertIsInstance(funds.load("VOO"), Report)
        self.assertEqual(download.call_count, 2)
