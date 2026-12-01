# OpenBB Market Terminal

A local, single-page market dashboard built on the [OpenBB Platform](https://github.com/OpenBB-finance/OpenBB). One Python file serves the data, one HTML file draws it, and everything runs on your own machine.

It shows on one screen:

- **World markets**: equity indices, FX, commodities and crypto, with day change and a one-month sparkline
- **US large-cap movers**: the top and bottom of a 30-stock list
- **Interactive chart**: candles, volume, SMA 20/50, ranges from 1 day to 5 years, key stats, analyst targets and FINRA short interest
- **Treasury curve** against a month earlier, plus **Macro** (FRED) and **Energy** (EIA oil and gas inventories) tabs
- **Sector heat map** of the SPDR sector ETFs
- **News**: market headlines, headlines for the charted symbol, and SEC filings
- **Watchlist** and a 10-day **earnings calendar** (US companies over $2B)
- A scrolling ticker tape and world clocks

Not affiliated with or endorsed by OpenBB.

## Setup

You need Python 3.11 or newer (tested with 3.14 on macOS).

```bash
git clone https://github.com/vmemphis1/openbb-market-terminal.git
cd openbb-market-terminal
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp keys.env.example keys.env
```

Optionally paste your API keys into `keys.env` (see below). Then start the server:

```bash
./start.command
```

On macOS you can also double-click `start.command`. It opens http://127.0.0.1:8700 in your browser after about 15 seconds. The first start can take a minute while OpenBB loads. You can also run the server directly with `.venv/bin/python server.py` (on Windows, `.venv\Scripts\python server.py`).

## API keys

All three keys are free and optional. Without them the board still runs on the sources that need no key (Yahoo Finance, the Federal Reserve, Nasdaq, SEC, FINRA and EIA's public gas storage report).

| Key in `keys.env` | What it turns on | Get one |
|---|---|---|
| `FRED_API_KEY` | Macro tab: CPI, payrolls, unemployment, rates, spreads | [fred.stlouisfed.org](https://fred.stlouisfed.org/docs/api/api_key.html) |
| `FINNHUB_API_KEY` | Live, second-by-second prices for US stocks, crypto and FX | [finnhub.io](https://finnhub.io/register) |
| `EIA_API_KEY` | Weekly oil inventories in the Energy tab | [eia.gov](https://www.eia.gov/opendata/register.php) |

`keys.env` is in `.gitignore`, so it is never committed. The server keeps the keys in memory and does not write them to OpenBB's settings in `~/.openbb_platform`.

## Using it

- **Command box**: type a ticker and press Enter to chart it. `+TICKER` adds it to the watchlist and `-TICKER` removes it. Press `/` to jump to the box. Tickers use Yahoo symbols, for example `AAPL`, `BHP.AX`, `^GSPC`, `EURUSD=X` or `BTC-USD`.
- **Click** any row, heat-map tile or tape item to chart it.
- **Chart**: drag to pan, scroll or pinch to zoom, and drag the price axis to stretch the price scale. Double-click the chart or press *reset* to see the whole range again. While the pointer is over the chart, the arrow keys pan, `+` and `-` zoom, and `0` resets.
- **Layout**: drag the gaps between columns and panels to resize them. Double-click a gap to go back to the default layout.

Your layout, watchlist, last charted symbol and chosen tab are saved in your browser's local storage, so each browser keeps its own.

## Customising

Everything on screen is set near the top of `server.py`:

- `GROUPS`: the symbols and labels for indices, FX, commodities, crypto, sectors and the stock list
- `NEWS_SYMBOLS`: the symbols whose headlines make up the market news feed
- `LIVE_24H`: which crypto and FX rows use the Finnhub live stream, and the Finnhub symbol for each
- `QUOTE_EVERY`, `NEWS_EVERY` and the other `*_EVERY` values: refresh intervals in seconds

The port is 8700 by default. Set the `PORT` environment variable to change it.

## Live prices

Quotes refresh from Yahoo Finance every 30 seconds. With a Finnhub key, these rows also update every second:

- **US stocks**, during regular US trading hours (the sector heat map picks up live ETF prices every 5 seconds)
- **Crypto** (from Coinbase) around the clock
- **FX** (from OANDA) around the clock on weekdays; forex is closed at weekends

Finnhub's free plan allows **50 symbols** and **one connection per key**. Five of the 50 are kept free for the charted symbol and watchlist tickers, so the last few sector ETFs stay on 30-second updates. If two copies of the terminal run with the same key, they knock each other's live stream off.

## Running it on another device

The server only listens on `127.0.0.1` and only accepts requests addressed to `localhost` or `127.0.0.1`. To use it from your phone or another computer, put it behind a private network such as Tailscale, or a tunnel with a login in front of it. Then add that hostname to `allowed_hosts` in `server.py`. Don't expose it publicly without access control, because it makes requests with your API keys.

## Data and disclaimer

Prices come from Yahoo Finance's chart endpoint, which is unofficial and may be delayed, rate-limited or changed without notice. Other data comes from the providers named above through OpenBB. Check each provider's terms before relying on it. This project is for personal use and education. It is not investment advice, and the data may be late or wrong.

## License

MIT, see [LICENSE](LICENSE). OpenBB and the other packages this project installs have their own licenses.
