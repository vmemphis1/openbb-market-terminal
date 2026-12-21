# OpenBB Market Terminal

A local, single-page market dashboard built on the [OpenBB Platform](https://github.com/OpenBB-finance/OpenBB). One Python file serves the data, one HTML file draws it, and everything runs on your own machine.

![Markets dashboard](screenshots/markets.png)

It shows on one screen:

- **World markets**: equity indices, FX, commodities and crypto, with day change and a one-month sparkline
- **US large-cap movers**: the top and bottom of a 30-stock list
- **Interactive chart**: pick the candle size, from 1 second to 1 month, and drag back through the whole history. It draws candles, hollow candles, Heikin Ashi, bars, a line, an area or a baseline, with indicators such as moving averages, Bollinger Bands, VWAP, RSI, MACD, Stochastic and ATR. Key stats, analyst targets and FINRA short interest sit under it
- **Treasury curve** against a month earlier, plus **Macro** (FRED) and **Energy** (EIA oil and gas inventories) tabs
- **Sector heat map** of the SPDR sector ETFs, with a stock heatmap and chart for each sector
- **News**: market headlines, headlines for the charted symbol, and SEC filings
- **Watchlist** and a 10-day **earnings calendar** (US companies over $2B)
- A scrolling ticker tape and world clocks

A second page, **Portfolio**, tracks what you own: add each purchase with the price you paid, and it shows the P&L for every holding and for the whole portfolio, in Australian dollars or another currency you choose. It can import a portfolio exported from Yahoo Finance.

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

On macOS you can also double-click `start.command`. It opens http://127.0.0.1:8700 in your browser when the server responds. You can also run the server directly with `.venv/bin/python server.py` (on Windows, `.venv\Scripts\python server.py`).

## Mac app

To open Market Terminal like any other app, without keeping a Terminal window open, double-click `install-app.command` once after the setup above. It adds Market Terminal to the Applications folder in your home folder and opens it.

After that, open it from Spotlight or the Dock. It starts the server in the background and opens http://127.0.0.1:8700 in your browser, keeping your layout and chart settings. Click the Dock icon to reopen the page if you close it. Quotes, charts and Energy can load while OpenBB starts. News, Macro and company details may take a little longer. When you're finished, right-click the Dock icon and choose **Quit** to stop the server the app started.

- The app reads your API keys from `keys.env`, the same as `start.command`.
- Each launch or Dock click checks the running server against the local Python files, `keys.env` and `requirements.txt`. The app restarts an outdated server automatically and reuses a current one. It doesn't download updates or install packages. If you edit the server while the app is open, click its Dock icon to load your changes.
- If you've set `PORT`, `OPENBB_PYTHON`, `PORTFOLIO_FILE` or `EXTRA_ALLOWED_HOSTS` in your shell, the app keeps the values they had when you ran `install-app.command`.
- Use one launcher at a time. `start.command` restarts a server already running from this project folder.
- If something goes wrong, the app shows a message with a **Show Log** button. The log is kept in `~/Library/Logs/Market Terminal.log`.
- The first time it opens, your Mac may ask whether Market Terminal can use the folder the project is in. Choose **Allow**.
- If you move or rename the project folder, double-click `install-app.command` again.

## Raspberry Pi

You can run Market Terminal on a Raspberry Pi and use it from your other devices over [Tailscale](https://tailscale.com). It needs the 64-bit version of Raspberry Pi OS. On the Pi, open Terminal and run:

```bash
git clone https://github.com/vmemphis1/openbb-market-terminal.git
cd openbb-market-terminal
bash pi/install.sh
```

The script installs what Market Terminal needs and sets up Tailscale if it isn't there yet. If the Pi isn't signed in to Tailscale, it shows a link. Open the link on any device and sign in. Then it starts Market Terminal as a service that starts by itself whenever the Pi turns on, and shares port 8700 with your Tailscale network only. When it's finished, it shows the address to open, such as `http://raspberrypi:8700/`.

- Installing OpenBB takes a while on a Pi, and each start takes a few minutes.
- Copy `keys.env`, and `portfolio.json` if you use the Portfolio page, into the project folder on the Pi, then run `sudo systemctl restart openbb-market-terminal`.
- Your watchlist is saved on the Pi, so every device that opens the Pi's address shares it. It starts with the default symbols, so add yours once with `+TICKER`. Your layout and chart settings are kept in each browser, so each screen can have its own.
- Finnhub allows one live connection per key, so don't run this copy and another one at the same time.
- To see what the service is doing, run `journalctl -fu openbb-market-terminal` on the Pi.
- To update, run `git pull` in the project folder, then `bash pi/install.sh` again.
- To stop it for good, run `sudo systemctl disable --now openbb-market-terminal` and `sudo tailscale serve --tcp 8700 off`.

## API keys

All three keys are free and optional. Without them the board still runs on the sources that need no key (Yahoo Finance, the Federal Reserve, Nasdaq, SEC, FINRA and EIA's public oil and gas reports).

| Key in `keys.env` | What it turns on | Get one |
|---|---|---|
| `FRED_API_KEY` | Macro tab: CPI, payrolls, unemployment, rates, spreads | [fred.stlouisfed.org](https://fred.stlouisfed.org/docs/api/api_key.html) |
| `FINNHUB_API_KEY` | Live, second-by-second prices for US stocks, crypto and FX | [finnhub.io](https://finnhub.io/register) |
| `EIA_API_KEY` | Fetch weekly oil inventories via the API. If the key is missing or the request fails, the Energy tab uses [EIA's public workbook](https://www.eia.gov/dnav/pet/xls/PET_SUM_SNDW_DCUS_NUS_W.xls). | [eia.gov](https://www.eia.gov/opendata/register.php) |

`keys.env` is in `.gitignore`, so it is never committed. The server keeps the keys in memory and does not write them to OpenBB's settings in `~/.openbb_platform`.

## Using it

- **Command box**: type a ticker and press Enter to chart it. `+TICKER` adds it to the watchlist and `-TICKER` removes it. Press `/` to jump to the box. Tickers use Yahoo symbols, for example `AAPL`, `BHP.AX`, `^GSPC`, `EURUSD=X` or `BTC-USD`.
- **Click** a market row or tape item to chart it.
- **Sectors** opens a stock heatmap when you click a sector. Use the dropdown to switch sectors. Click a stock or a holdings row to chart it, then click the ETF price above the map to return to the fund chart. **All sectors** or **Esc** restores the dashboard.
- **Chart**: choose a candle size with the buttons above the chart. Drag to move through time, and older candles load as you go, back to the start of the symbol's history. Scroll or pinch to zoom, and drag the price axis to stretch the price scale. Double-click the chart or press **Reset** to go back to the latest candles. **Log** switches to a logarithmic price scale. The style menu next to the candle sizes changes how prices are drawn, and **Indicators** adds, edits and removes indicators (you can change each one's settings and colour). While the pointer is over the chart, the arrow keys pan, `+` and `-` zoom, and `0` resets. Times on the chart are the exchange's local time.
- **Layout**: drag the gaps between columns and panels to resize them. Double-click a gap to go back to the default layout.

Your watchlist is saved on your computer in `watchlist.json`, in the same folder as `portfolio.json`, so every browser and device that opens the terminal shares it. Each change keeps the previous version as `watchlist.json.bak`. If the server can't be reached for a moment, changes wait in the browser and are sent when it's back. The first browser to open a new copy of the terminal brings its watchlist along.

Your layout, last charted symbol, chosen tab and chart settings are saved in your browser's local storage, so each browser keeps its own.

![Chart with Bollinger Bands and MACD, Macro (FRED) panel, SEC filings and earnings calendar](screenshots/indicators-macro.png)

*Chart with Bollinger Bands and MACD, alongside the Macro (FRED), SEC Filings and Earnings tabs.*

### Sector heatmaps

![Technology holdings with the XLK chart and ETF weights](screenshots/sector-map.png)

Each rectangle's area reflects the stock's share of the ETF's equity holdings. The table shows the fund weights reported by State Street. Cash and derivatives are excluded. Color shows the regular session's percentage change from Yahoo Finance. Hover or focus a tile for details. The table includes even the smallest holdings.

The server loads only the sector you open. It caches holdings for six hours and batches stock quotes in groups of up to 20. The visible map checks for updates once a minute. Unavailable quotes show a dash in the table. The browser requests company logos for larger tiles from [LogoAPI](https://logoapi.sh/) and falls back to text if they fail.

### How far back the chart goes

Yahoo Finance only keeps short candles for a limited time, so the chart stops loading older candles at these limits:

| Candle size | History |
|---|---|
| 1 second | Crypto: years (from Binance). US stocks and FX: from when the server started watching the symbol, up to the last hour (needs a Finnhub key) |
| 1 minute | The last 30 days |
| 5 and 15 minutes | The last 60 days |
| 1 and 4 hours | The last 2 years |
| 1 day, 1 week, 1 month | The whole history |

One-second crypto candles come from Binance's public market data and are priced in USDT, a US dollar stablecoin, so they can differ from the US dollar price by a fraction of a percent. One-second candles for stocks and FX are built from Finnhub's live trades, so they only exist for symbols on the live stream (see [Live prices](#live-prices)).

## Portfolio

Open it with the **Portfolio** link at the top of the page, or go to http://127.0.0.1:8700/portfolio.

![Portfolio page](screenshots/portfolio.png)

- **Add a holding**: enter the Yahoo symbol, the quantity, the price you paid per unit and, ideally, the date you bought. After you type the symbol, the form shows the company name and the currency it trades in, which is the currency to enter the price in. **Use this price** fills in the closing price on the date you entered, or the latest price if you left the date empty. Fees are optional and count towards the cost.
- **Several purchases of the same stock** are kept as separate lots and shown as one holding with an average cost. Click a holding to see its lots, and to edit or delete one.
- **P&L** is shown in the currency picked at the top (Australian dollars to start with). For holdings in another currency, the cost is converted at the exchange rate on the day you bought and the value at today's rate, so the P&L includes currency moves. **Currency effect** shows how much of the P&L came from exchange rates, and hovering over a holding's P&L splits it into price and currency. A purchase without a date is converted at today's rate for both.
- **Today** is the change since the previous close. The **Allocation** panel shows how the portfolio is split by holding or by currency.
- **Import from Yahoo Finance**: open your portfolio on the Yahoo Finance website, choose **Export**, and import the downloaded CSV with **Import CSV**. Rows without a quantity or purchase price, such as watchlist-only rows, are skipped and listed. Other CSV files work too if they have Symbol, Quantity and Purchase Price columns (dates such as 15/03/2024 are read day first). Tick **Replace current holdings** to start over from the file instead of adding to what is there.
- **Export CSV** downloads your holdings in the same layout as a Yahoo Finance export, as a backup or to move them elsewhere.

Prices come from Yahoo Finance and refresh every 30 seconds while the portfolio is visible and when you return to the tab. London prices are in pence (GBp), as on Yahoo, so enter what you paid in pence too.

Holdings are saved on your computer in `portfolio.json` next to `server.py`, not in the browser, so every browser sees the same portfolio. Each change keeps the previous version as `portfolio.json.bak`. Both files are in `.gitignore`. To keep the file somewhere else, set the `PORTFOLIO_FILE` environment variable to its path. Sales are not tracked: when you sell, edit or delete the lot.

## Customising

Everything on screen is set near the top of `server.py`:

- `GROUPS`: the symbols and labels for indices, FX, commodities, crypto, sectors and the stock list
- `NEWS_SYMBOLS`: the symbols whose headlines make up the market news feed
- `LIVE_24H`: which crypto and FX rows use the Finnhub live stream, and the Finnhub symbol for each
- `QUOTE_EVERY`, `NEWS_EVERY` and the other `*_EVERY` values: refresh intervals in seconds

The port is 8700 by default. Set the `PORT` environment variable to change it.

The portfolio calculations, the shared watchlist and the chart's candle handling have tests, which you can run with `.venv/bin/python -m unittest test_portfolio test_watchlist test_bars`.

## Live prices

Quotes refresh from Yahoo Finance every 30 seconds. With a Finnhub key, these rows also update every second:

- **US stocks**, during regular US trading hours (the sector heat map picks up live ETF prices every 5 seconds)
- **Crypto** (from Coinbase) around the clock
- **FX** (from OANDA) around the clock on weekdays; forex is closed at weekends

Finnhub's free plan allows **50 symbols** and **one connection per key**. Five of the 50 are kept free for the charted symbol and watchlist tickers, so the last few sector ETFs stay on 30-second updates. If two copies of the terminal run with the same key, they knock each other's live stream off.

## Running it on another device

The server only listens on `127.0.0.1` and only accepts requests addressed to `localhost` or `127.0.0.1`. To use it from your phone or another computer, put it behind a private network such as Tailscale, or a tunnel with a login in front of it. Then list that hostname in the `EXTRA_ALLOWED_HOSTS` environment variable, with commas between several names. The [Raspberry Pi](#raspberry-pi) setup does this for you with Tailscale. Don't expose it publicly without access control, because it makes requests with your API keys.

## Data and disclaimer

Prices come from Yahoo Finance's chart endpoint, which is unofficial and may be delayed, rate-limited or changed without notice. One-second crypto candles come from Binance's public market data. Other data comes from the providers named above through OpenBB. Check each provider's terms before relying on it. This project is for personal use and education. It is not investment advice, and the data may be late or wrong.

## License

MIT, see [LICENSE](LICENSE). OpenBB and the other packages this project installs have their own licenses.
