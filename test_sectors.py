"""Offline tests for sector holdings, quote coverage and web icons."""

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import sectors
import server


def workbook_rows():
    return iter([
        ("Ticker Symbol:", "XLF"),
        ("Holdings:", "As of 18-Dec-2026"),
        ("Name", "Ticker", "Other", "Weight"),
        ("US DOLLAR", "-", None, 1),
        ("Bank", "JPM", None, 9),
        ("Fund future", "IXAH7", None, .02),
        ("Class B", "BRK.B", None, 12),
        ("Rights", "2602335D", None, .1),
        ("Not held", "XYZ", None, 0),
        (None, None, None, None),
    ])


class SectorTests(unittest.TestCase):
    def test_holdings(self):
        date, stocks = sectors.parse_holdings(workbook_rows(), "XLF")
        self.assertEqual(date, "As of 18-Dec-2026")
        self.assertEqual([s["symbol"] for s in stocks], ["BRK-B", "JPM"])
        self.assertEqual(stocks[0]["weight"], 12)
        with self.assertRaises(ValueError):
            sectors.parse_holdings(workbook_rows(), "XLK")

    @patch("sectors.requests.get")
    def test_partial_response_uses_regular_session(self, get):
        meta = {"regularMarketTime": 1797627601, "regularMarketPrice": 120,
                "regularMarketChangePercent": -1.3, "fulldayChangePercent": 2}
        get.return_value.json.return_value = {"spark": {"result": [
            {"symbol": "JPM", "response": [{"meta": meta}]},
            {"symbol": "ABC", "response": []},
            {"symbol": "BAD", "response": [{"meta": {**meta, "regularMarketPrice": "NaN"}}]},
        ]}}
        self.assertEqual(sectors.quote_batch(["JPM", "ABC", "BAD"]),
                         {"JPM": {"price": 120, "pct": -1.3, "date": "2026-12-18"}})

    @patch.dict(sectors.holdings_cache, clear=True)
    @patch.dict(sectors.map_cache, clear=True)
    @patch("sectors.quote_batch")
    @patch("sectors.fetch_holdings")
    def test_batching_and_reuse(self, holdings, batch):
        holdings.return_value = ("report", [{"symbol": str(i), "weight": 1} for i in range(41)])
        batch.return_value = {"0": {"price": 100, "pct": 0, "date": "2026-12-18"}}
        first = sectors.sector_map("XLK")
        self.assertEqual(sorted(len(call.args[0]) for call in batch.call_args_list), [1, 20, 20])
        self.assertNotIn("pct", first["stocks"][1])
        self.assertEqual(sectors.sector_map("XLK"), first)
        self.assertEqual(batch.call_count, 3)
        sectors.map_cache["XLK"] = (0, first)
        batch.return_value = {}
        cached = sectors.sector_map("XLK")
        self.assertTrue(cached["stale"])
        self.assertEqual(cached["stocks"], first["stocks"])
        holdings.assert_called_once_with("XLK")

    def test_site_assets_and_allowed_funds(self):
        client = TestClient(server.app, base_url="http://localhost")
        for path in ("/", "/portfolio"):
            page = client.get(path).text
            for icon in ("/favicon.ico", "/favicon.svg", "/apple-touch-icon.png"):
                self.assertIn(icon, page)
                response = client.get(icon)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.headers["content-type"].startswith("image/"))
        for asset in ("sector.js", "sector.css"):
            self.assertEqual(client.get("/static/" + asset).status_code, 200)
        with patch("server.sector_map", return_value={"etf": "XLK"}) as fetch:
            self.assertEqual(client.get("/api/sector/AAPL").status_code, 404)
            self.assertEqual(client.get("/api/sector/xlk").json(), {"etf": "XLK"})
            fetch.assert_called_once_with("XLK")


if __name__ == "__main__":
    unittest.main()
