"""Offline checks for the EIA Energy panel."""

import unittest
from datetime import date, timedelta
from unittest.mock import patch

from curl_cffi.requests.exceptions import HTTPError

from oil import OIL, inventory_rows, oil_inventories


def points():
    for week in range(26):
        day = date(2026, 12, 11) - timedelta(weeks=week)
        for i, code in enumerate(OIL):
            yield code, day.isoformat(), str(400000 - week * 1000 + i)


class OilTests(unittest.TestCase):
    @patch("oil.urlopen")
    @patch("oil.requests.get")
    def test_api_history_is_chronological_and_in_millions(self, get, urlopen):
        get.return_value.json.return_value = {"response": {"data": [
            {"series": code, "period": day, "value": value} for code, day, value in points()
        ]}}
        rows = oil_inventories("test-key")
        urlopen.assert_not_called()
        self.assertEqual([r["label"] for r in rows], list(OIL.values()))
        self.assertEqual(rows[0]["date"], "2026-12-11")
        self.assertEqual(rows[0]["history"], list(range(377, 401)))
        self.assertEqual((rows[0]["prev"], rows[0]["value"]), (399, 400))

    @patch("oil.urlopen")
    @patch("oil.xlrd.open_workbook")
    @patch("oil.requests.get")
    def test_html_403_uses_workbook_by_series_code(self, get, open_workbook, urlopen):
        response = get.return_value
        response.raise_for_status.side_effect = HTTPError("403 text/html")
        book = open_workbook.return_value
        book.datemode = 0
        book.sheet_names.return_value = ["Contents", "Data 6"]
        sheet = book.sheet_by_name.return_value
        sheet.nrows = 5
        sheet.row_values.return_value = ["Sourcekey", "other", *reversed(OIL)]
        data = {3: [46360, 0, 1000, 2000, 3000, 4000, 5000],
                4: [46367, 0, 1500, 2500, 3500, 4500, 5500]}
        sheet.cell_value.side_effect = lambda row, col: data[row][col]
        rows = oil_inventories("test-key")
        response.json.assert_not_called()
        self.assertEqual(rows[0]["date"], "2026-12-11")
        self.assertEqual(rows[0]["history"], [5, 5.5])
        self.assertEqual(rows[-1]["history"], [1, 1.5])

    @patch("oil.workbook_points", side_effect=points)
    @patch("oil.requests.get")
    def test_no_key_and_incomplete_api_use_report(self, get, workbook):
        expected = inventory_rows(points())
        self.assertEqual(oil_inventories(None), expected)
        get.assert_not_called()
        get.return_value.json.return_value = {"response": {"data": [
            {"series": code, "period": day, "value": value}
            for code, day, value in points() if code != "WKJSTUS1"
        ]}}
        self.assertEqual(oil_inventories("test-key"), expected)
        self.assertEqual(workbook.call_count, 2)

    @patch("oil.urlopen", side_effect=TimeoutError)
    @patch("oil.requests.get", side_effect=HTTPError("403 api_key=test-key"))
    def test_both_sources_down(self, get, urlopen):
        with self.assertRaisesRegex(RuntimeError, "EIA weekly oil data unavailable") as caught:
            oil_inventories("test-key")
        self.assertNotIn("test-key", str(caught.exception))

    def test_reject_mixed_dates_and_missing_prior_week(self):
        for missing in ("2026-12-11", "2026-12-04"):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                inventory_rows(p for p in points() if p[:2] != ("WKJSTUS1", missing))


if __name__ == "__main__":
    unittest.main()
