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

The **Portfolio** page tracks trades, cash, income, fees and investment returns in Australian dollars or another currency you choose. It can import buys and sells from Yahoo Finance.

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

Open **Portfolio** from Markets or go to http://127.0.0.1:8700/portfolio. This is a local journal. Entries never place orders or connect to a broker.

### Record a transaction

1. Select **Deposit** to record cash, then **Buy** to enter the Yahoo symbol, date, quantity, price per unit and optional brokerage. Trade prices and fees use Yahoo quote units, including pence for GBp. Check the suggested closing price against your actual trade.
2. Use **Sell** for a partial or full sale. **Holdings** shows the remaining lots. **Journal** shows all original entries, including closed purchases, newest first. Editing a buy changes the original quantity and fees. Changes recalculate all later balances and sales. A sale cannot exceed the quantity held on that date.
3. For **Distribution**, enter the symbol and total cash received. Record any reinvestment as another buy. Use **Fee** for a separate expense and **Withdrawal** for cash removed. Enter positive amounts in major currency units (e.g. GBP, even for a GBp stock).
4. Choose the reporting currency (initially AUD) and the ASX 200 or S&P 500 benchmark. These choices affect the report only.

For example, deposit AUD 1,000 and buy 5 units at AUD 100 with AUD 5 brokerage. Selling 2 at AUD 110 with AUD 1 brokerage realizes AUD 17. The remaining 3 units cost AUD 303. After a distribution of AUD 20, a separate fee of AUD 5 and a withdrawal of AUD 100, cash is AUD 629. At AUD 115 per unit, unrealized gain is AUD 42 and the portfolio is worth AUD 974.

### Accounting and data limits

- **First in, first out (FIFO)** by symbol. Purchase fees are split in proportion to units. Realized gain is sale proceeds less sale fees and the consumed purchase costs. Unrealized gain uses remaining costs. This is a tracking convention. Taxes, splits, other corporate actions and return-of-capital adjustments are outside the model.
- **Cash** stays in separate currency balances. There is no automatic currency exchange. Buys consume available cash in the trade currency. Any shortfall generates a visible assumed deposit on the purchase date, so old purchases work without fabricated cash debt. Record actual deposits before or on purchase dates to replace these assumptions. Sales and distributions add cash. Fees and withdrawals reduce it. Negative balances are flagged and block returns.
- **Ordering** uses calendar dates, with undated purchases first as estimated opening lots. On the same day, deposits precede distributions, buys, sales, fees and withdrawals in that order. Ties within a type keep file order. If a same-day sale funded a buy, check for an assumed deposit.
- **FX** comes from Yahoo daily data in exchange-local dates. Foreign costs use purchase-date rates, sale proceeds use sale-date rates and other cash entries use their own dates. These are market proxies for execution rates. The latest earlier close up to seven calendar days old is marked estimated with its date. Missing history, including before the first observation, leaves affected amounts and returns blank. Spot FX only values current assets and cash. Trade currency is inferred from the latest Yahoo quote, including for sold symbols. Crypto pairs without a quote use the currency in their symbol, such as AUD for MATIC-AUD. Any other unavailable currency can therefore prevent rebuilding the cash ledger.
- **Net gain**, used for returns, is current holdings plus cash less net external funding. It includes cash FX movements, distributions and expenses. The daily change and allocation use priced open positions only. Daily change uses current FX for both prices. Portfolio quotes refresh every 30 seconds while visible. FX and index history are cached for 15 minutes. Market sessions and the latest prices may be asynchronous or intraday.
- **Modified Dietz** is a cumulative, approximate return from the first entry through the server's current date. Starting from zero, divide net gain by the sum of signed external flows weighted by the fraction of calendar days remaining. A first-day deposit has weight one and a final-day withdrawal has weight zero. Deposits (including assumed ones) and withdrawals are external. Trades, income and fees are internal. The estimate can be sensitive to large flows and volatility. It requires dated entries, positive weighted capital, complete valuations and FX, and open quotes no more than seven days old. See the [GIPS handbook, calculation methodology](https://www.gipsstandards.org/wp-content/uploads/2021/04/gips-standards-handbook-firms.pdf#page=111).
- **Benchmark** invests the identical dated flows in fractional units of a price index (Yahoo `^AXJO` in AUD or `^GSPC` in USD) converted to the selected currency. It uses the same denominator. The difference is portfolio minus benchmark in percentage points. The index excludes dividends and trading costs, while portfolio results include recorded income and costs. Prior closes within seven days are used where a date has no close. Missing index data, missing benchmark FX or a withdrawal larger than the hypothetical investment leaves the comparison unavailable.

### ETF exposure

Open **Portfolio → ETF exposure**. The terminal uses your current priced holdings in the selected reporting currency, excluding portfolio cash. It downloads public holdings reports on demand and multiplies each fund's portfolio weight by the reported security weights. For example, an ETF at 25% of priced holdings with 8% in a stock adds 2 percentage points to that stock. If you also hold 3% directly, the combined exposure is 5%.

- **Companies** lists securities by combined weight, estimated value and contributions from direct shares and individual funds. Search by symbol, name, fund, sector or country. Use **Show more** to browse beyond the first 50.
- **Overlap** filters to securities held through two or more top-level positions. Multiple paths within a single fund count as one source.
- **Sectors** and **Countries** use the latest available classification for a matched security. Issuer industries are grouped into broad sectors. Country is the issuer's reported classification and may differ from trading venue, sales geography or currency. Unclassified weights stay visible. Extra IVV, A200.AX or BGBL.AX reports can supply labels for matching securities without adding investments.
- **Coverage** shows each report date, the portion identified and any missing data. Choose a fund to inspect its individual holdings and contribution. DHHF.AX and VDHG.AX include one layer of underlying equity funds. Indented rows show that layer. Bonds, cash, derivatives and unresolved assets stay outside the equity breakdown.

| Issuer | Supported Yahoo symbols |
| --- | --- |
| Vanguard | VAS.AX, VGS.AX, VGAD.AX, VISM.AX, VDHG.AX, VTS.AX, VEU.AX, VOO, VTI, VT, VXUS, VEU |
| Betashares | A200.AX, BGBL.AX, NDQ.AX, DHHF.AX |
| iShares | IOZ.AX, IVV.AX, IVV |
| Invesco | QQQ |
| VanEck | QUAL.AX |
| State Street | SPY, SPDW, SPEM, XLK, XLF, XLV, XLE, XLY, XLP, XLI, XLB, XLU, XLRE, XLC |

Use the exchange suffix for Australian listings. IVV.AX uses the underlying iShares table, skipping the wrapper. VTS.AX and VTI share a Vanguard report, as do VEU.AX and VEU. The **Markets** sector heatmaps still use the original eleven sector ETFs.

**Limits.** Overlap uses security identifiers. Share classes, cross-listings and unmatched market identifiers can stay separate. SPDW and SPEM use SEDOL identifiers because the workbooks lack listing markets. Direct positions require Yahoo's equity classification. Unpriced holdings are listed separately and excluded from the denominator. Unsupported priced funds remain in the denominator, so the breakdown shows the gap. A report is rejected for missing, future or stale dates, invalid weights, or reported coverage outside 90–101%. Monthly Vanguard files can be up to 62 days old, other reports up to 7 days. Values are estimates across different reporting dates. Weights are never rescaled and may exceed 100% slightly. Public reports are cached in memory for six hours, failed requests for five minutes. Issuer requests contain only public fund identifiers. No broker or API key is needed.

### Storage, import and backup

The server shares `portfolio.json` next to `server.py` across browsers. Override its location with `PORTFOLIO_FILE`. Reading a legacy file leaves it untouched. Purchases stay in `lots`. Saving a non-purchase adds `events` and sets version 2. Writes keep the previous file as `portfolio.json.bak` and replace the file atomically. **Back up the full JSON separately before switching versions.** Older servers ignore events and can discard them on write.

**Import CSV** accepts Yahoo Finance exports or files with Symbol, Quantity and Purchase Price columns. Dates such as 15/03/2024 are read day first. A Transaction Type column marks each row as a buy or a sell. Rows without one are read as buys. Sells need a date and cannot exceed the quantity held on that date. Review skipped rows and undated purchases. **Replace current holdings** replaces all buys and sells. It is disabled while cash entries exist, and it refuses a file with no sells when the journal has some. **Export CSV** contains open lots with their remaining fees only. Use JSON for a complete backup.

## Customising

Everything on screen is set near the top of `server.py`:

- `GROUPS`: the symbols and labels for indices, FX, commodities, crypto, sectors and the stock list
- `NEWS_SYMBOLS`: the symbols whose headlines make up the market news feed
- `LIVE_24H`: which crypto and FX rows use the Finnhub live stream, and the Finnhub symbol for each
- `QUOTE_EVERY`, `NEWS_EVERY` and the other `*_EVERY` values: refresh intervals in seconds

The port is 8700 by default. Set the `PORT` environment variable to change it.

The portfolio calculations, the shared watchlist and the chart's candle handling have tests, which you can run with `.venv/bin/python -m unittest test_portfolio test_journal test_exposure test_watchlist test_bars`.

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
