"""Tests for watchlist.py. Run: python -m unittest test_watchlist"""

import json
import tempfile
import threading
import unittest
from pathlib import Path

from watchlist import MAX_SYMBOLS, Watchlist


class WatchlistTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "watchlist.json"
        self.w = Watchlist(self.path)

    def tearDown(self):
        self.dir.cleanup()

    def test_no_watchlist_until_one_is_saved(self):
        self.assertIsNone(self.w.symbols())
        self.assertFalse(self.path.exists())

    def test_first_device_starts_it_and_later_starts_change_nothing(self):
        self.assertEqual(self.w.change(start=["AAPL", "BHP.AX", "AAPL"]), ["AAPL", "BHP.AX"])
        self.assertEqual(self.w.change(start=["MSFT"]), ["AAPL", "BHP.AX"])
        self.assertEqual(self.w.symbols(), ["AAPL", "BHP.AX"])

    def test_add_and_remove(self):
        self.w.change(start=["AAPL"])
        self.assertEqual(self.w.change(add="^GSPC"), ["AAPL", "^GSPC"])
        self.assertEqual(self.w.change(add="AAPL"), ["AAPL", "^GSPC"])
        self.assertEqual(self.w.change(remove="AAPL"), ["^GSPC"])
        self.assertEqual(self.w.change(remove="NOPE"), ["^GSPC"])
        self.assertEqual(json.loads(self.path.read_text())["symbols"], ["^GSPC"])

    def test_a_change_before_any_start_makes_the_watchlist(self):
        self.assertEqual(self.w.change(add="CBA.AX"), ["CBA.AX"])
        self.assertEqual(self.w.symbols(), ["CBA.AX"])

    def test_changes_from_two_devices_both_stay(self):
        self.w.change(start=["AAPL"])
        self.w.change(add="NVDA")      # from the Mac
        self.w.change(add="BHP.AX")    # from the phone, which hadn't seen NVDA yet
        self.w.change(remove="AAPL")   # from the phone
        self.assertEqual(self.w.symbols(), ["NVDA", "BHP.AX"])

    def test_keeps_the_previous_version(self):
        self.w.change(start=["AAPL"])
        self.w.change(add="MSFT")
        backup = json.loads(self.path.with_name("watchlist.json.bak").read_text())
        self.assertEqual(backup["symbols"], ["AAPL"])
        self.assertFalse(self.path.with_name("watchlist.json.tmp").exists())

    def test_refuses_invalid_symbols_without_saving(self):
        for bad in ["", "aapl", "A B", "<script>", "X" * 16]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.w.change(add=bad)
        with self.assertRaises(ValueError):
            self.w.change(start=["AAPL", "bad one"])
        self.assertIsNone(self.w.symbols())

    def test_has_a_size_limit(self):
        self.w.change(start=[f"S{i}" for i in range(MAX_SYMBOLS)])
        with self.assertRaises(ValueError):
            self.w.change(add="ONEMORE")
        self.assertEqual(len(self.w.change(remove="S0")), MAX_SYMBOLS - 1)

    def test_refuses_a_damaged_file(self):
        self.path.write_text('{"symbols": "AAPL"}')
        with self.assertRaises(ValueError):
            self.w.symbols()

    def test_changes_at_the_same_moment_are_all_kept(self):
        self.w.change(start=[])
        threads = [threading.Thread(target=self.w.change, kwargs={"add": f"T{i}"}) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(self.w.symbols()), sorted(f"T{i}" for i in range(20)))


if __name__ == "__main__":
    unittest.main()
