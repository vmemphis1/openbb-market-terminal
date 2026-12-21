"""Offline checks for startup and the Mac app's server version check."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server


class StartupTests(unittest.TestCase):
    def test_version_tracks_backend_and_settings_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("server.py", "oil.py", "keys.env", "requirements.txt"):
                path = root / name
                path.write_text("old")
                previous = server.server_version(root)
                path.write_text("new")
                self.assertNotEqual(previous, server.server_version(root))
                path.unlink()
                self.assertNotEqual(previous, server.server_version(root))
            original = server.server_version(root)
            for name in ("portfolio.json", "index.html", "portfolio.html", "test_oil.py"):
                (root / name).write_text("change")
            self.assertEqual(original, server.server_version(root))

    def test_health_checks_version_only_on_request(self):
        with patch.object(server, "server_version", return_value=server.START_VERSION) as version:
            self.assertEqual(server.health().body, b"market-terminal ready")
            version.assert_not_called()
            self.assertEqual(server.health(True).body, b"market-terminal current")
            version.return_value = b"different"
            self.assertEqual(server.health(True).body, b"market-terminal stale")


if __name__ == "__main__":
    unittest.main()
