"""The watchlist, kept on the server so every device that opens the terminal shares it.

Devices send one change at a time (add a symbol, or remove one) rather than the whole
list, so two devices changing it at once never undo each other's changes.
"""

import json
import os
import re
import shutil
import threading
from pathlib import Path

SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,14}$")  # the same rule as the command box
MAX_SYMBOLS = 200


class Watchlist:
    """Symbols kept in a JSON file. Every write is atomic and keeps the previous version
    as <name>.bak. Until a device first saves one, there is no file and no watchlist."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _read(self):
        if not self.path.exists():
            return None
        symbols = json.loads(self.path.read_text("utf-8"))["symbols"]
        if not isinstance(symbols, list) or not all(isinstance(s, str) for s in symbols):
            raise ValueError(f"{self.path.name} isn't in the expected format")
        return symbols

    def _write(self, symbols):
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "symbols": symbols}, indent=1), "utf-8")
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_name(self.path.name + ".bak"))
        os.replace(tmp, self.path)

    def symbols(self):
        with self.lock:
            return self._read()

    def change(self, add=None, remove=None, start=None):
        """Applies one change and returns the watchlist. start sets the first watchlist,
        and only does anything when there isn't one yet."""
        for s in [add, remove, *(start or [])]:
            if s is not None and not SYMBOL.match(s):
                raise ValueError(f"{s!r} isn't a valid symbol")
        with self.lock:
            current = self._read()
            if current is None:
                if start is None:
                    current = []
                else:
                    current = list(dict.fromkeys(start))[:MAX_SYMBOLS]
                    self._write(current)
                    return current
            symbols = list(current)
            if add is not None and add not in symbols:
                if len(symbols) >= MAX_SYMBOLS:
                    raise ValueError(f"the watchlist can hold up to {MAX_SYMBOLS} symbols")
                symbols.append(add)
            if remove is not None:
                symbols = [s for s in symbols if s != remove]
            if symbols != current or not self.path.exists():
                self._write(symbols)
            return symbols
