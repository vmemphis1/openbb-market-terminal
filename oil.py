"""Weekly US petroleum stocks from the EIA API and public historical workbook."""

import math
from datetime import date, timedelta
from urllib.request import urlopen

import xlrd
from curl_cffi import requests

OIL = {"WCESTUS1": "Crude ex-SPR", "WCSSTUS1": "Strategic reserve", "WGTSTUS1": "Gasoline",
       "WDISTUS1": "Distillate", "WKJSTUS1": "Jet fuel"}
WORKBOOK = "https://www.eia.gov/dnav/pet/xls/PET_SUM_SNDW_DCUS_NUS_W.xls"


def api_points(key):
    params = [
        ("api_key", key),
        ("frequency", "weekly"),
        ("data[0]", "value"),
        ("start", (date.today() - timedelta(days=200)).isoformat()),
        ("sort[0][column]", "period"),
        ("sort[0][direction]", "asc"),
        ("length", "500"),
    ] + [("facets[series][]", code) for code in OIL]
    response = requests.get("https://api.eia.gov/v2/petroleum/sum/sndw/data/",
                            params=params, impersonate="chrome", timeout=30)
    response.raise_for_status()
    for item in response.json()["response"]["data"]:
        yield item["series"], item["period"], item["value"]


def workbook_points():
    # The public workbook has the same source keys and units as the API.
    with urlopen(WORKBOOK, timeout=30) as response:
        book = xlrd.open_workbook(file_contents=response.read(), on_demand=True)
    with book:
        for name in book.sheet_names():
            if not name.startswith("Data "):
                continue
            sheet = book.sheet_by_name(name)
            columns = [(i, code) for i, code in enumerate(sheet.row_values(1)) if code in OIL]
            if not columns:
                continue
            for row in range(max(3, sheet.nrows - 24), sheet.nrows):
                day = xlrd.xldate_as_datetime(sheet.cell_value(row, 0), book.datemode).date()
                for col, code in columns:
                    yield code, day.isoformat(), sheet.cell_value(row, col)
            if len(columns) == len(OIL):
                break


def inventory_rows(points):
    by_code = {code: {} for code in OIL}
    for code, day, raw in points:
        if code not in by_code or raw in (None, ""):
            continue
        value = float(raw)
        if math.isfinite(value):
            by_code[code][date.fromisoformat(day)] = value / 1000

    # The table has one date header and reports changes against the prior week.
    rows = []
    for code, label in OIL.items():
        series = sorted(by_code[code].items())
        if len(series) < 2 or series[-1][0] - series[-2][0] != timedelta(weeks=1):
            raise ValueError("Missing weekly inventory data")
        day = series[-1][0].isoformat()
        if rows and day != rows[0]["date"]:
            raise ValueError("Inconsistent reporting weeks")
        values = [v for _, v in series[-24:]]
        rows.append({"label": label, "unit": "M bbl", "date": day,
                     "value": values[-1], "prev": values[-2], "history": values})
    return rows


def oil_inventories(key):
    if key:
        try:
            return inventory_rows(api_points(key))
        except (requests.RequestsError, KeyError, TypeError, ValueError):
            # EIA can return an HTML 403 instead of JSON. Never expose the keyed URL.
            pass
    try:
        return inventory_rows(workbook_points())
    except (OSError, xlrd.XLRDError, ValueError, IndexError, TypeError):
        raise RuntimeError("EIA weekly oil data unavailable. Retrying in two minutes.") from None
