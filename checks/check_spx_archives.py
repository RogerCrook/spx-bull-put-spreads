"""Compare historical SPX books with public tables and reconstruct a VIX proxy.

Run from the project root with python -B checks/check_spx_archives.py
Use --verify-history to check the local VIX series against Cboe online.
Use --tables with public comparison records on standard input to run only
the archived quote check. See the historical validation note for sources.
No output files. No filling of missing prices or selection by closeness.
"""
import csv
import sys
from datetime import date, timedelta
from math import exp, isfinite, sqrt
from statistics import median

import pandas as pd

from check_spx_books import COB, DX, rates

# The reader only parses a raw daily file. Do not import either vendor's build script.
sys.path.insert(0, str(COB / "method"))
from cw_reader import read_file

CAL = pd.read_csv(COB / "method/sessions.csv", index_col="Date")
COVER = pd.read_csv(COB / "validation/session_coverage.csv", index_col="day")
# A nonempty repeat_of marks a copied book excluded in the original preparation.
REPEATS = set(COVER.loc[COVER.repeat_of.notna()].index)


def cobweb(day):
    """Return the standard sections of a dated book. Thursday labels are retained."""
    filename = CAL.at[day, "file_date"] + "-StockAndOptionQuoteForSPX.csv"
    _, rows, _, _ = read_file(COB / "raw/SPX" / filename)
    return [(expiry, k, cb, ca, pb, pa) for tag, expiry, k, cb, ca, pb, pa in rows
            if tag == "regular"]


def dx_month(month):
    """Read only needed columns. Keep the last equity observation on each session."""
    path = DX / "raw" / ("spx_30x_" + month.replace("-", "") + ".txt")
    names = ["QUOTE_READTIME", "QUOTE_DATE", "EXPIRE_DATE", "STRIKE", "C_BID", "C_ASK",
             "P_BID", "P_ASK"]
    # Raw headings are bracketed. usecols avoids reading Greeks and other unused fields.
    table = pd.read_csv(path, skipinitialspace=True, low_memory=False,
                        usecols=["[" + name + "]" for name in names])
    table.columns = table.columns.str.strip("[]")
    # Close is 16:00 or 13:00. map looks up the final options time for each day.
    close = table.QUOTE_DATE.map(CAL.end).str[:2] + ":00"
    last = table.QUOTE_READTIME.str[11:16] == close
    table = table.loc[last, names[1:]].copy()  # preserve the stated column order
    for name in names[3:]:
        # Blank fields give NaN. No missing bid is replaced with an actual price.
        table[name] = pd.to_numeric(table[name], errors="coerce")
    result = {}
    for day, group in table.groupby("QUOTE_DATE"):
        # Iterate over ordinary tuples in the same order as cobweb().
        result[day] = list(group[names[2:]].itertuples(index=False, name=None))
    return result


def by_contract(rows):
    """Skip ambiguous records, even if a repeated key has identical prices."""
    quotes = {}
    for expiry, strike, cb, ca, pb, pa in rows:
        for side, bid, ask in [("C", cb, ca), ("P", pb, pa)]:
            key = expiry, side, strike
            if key in quotes or not (isfinite(bid) and isfinite(ask) and 0 <= bid <= ask):
                quotes[key] = None
            else:
                quotes[key] = bid, ask
    return quotes


def tables():
    """Dates use the exchange session and the vendor's last-trading-day convention.

    Supply CSV lines without a header. Each line gives session, last trading
    date, C or P, strike, public bid, public ask. For a fund mark replace
    bid and ask with a single per-unit valuation. Keep quotations out of the repo.
    """
    groups = {}
    for row in csv.reader(sys.stdin):
        day, expiry, side, strike = row[:4]
        key = expiry, side, float(strike)
        group = groups.setdefault(day, {})  # start an empty dictionary on the first row
        assert key not in group and len(row) in (5, 6)
        group[key] = [float(v) for v in row[4:]]
    for day, refs in sorted(groups.items()):
        books = {}
        if day in REPEATS:
            print(day, "Cobweb excluded as a repeated book")
        else:
            books["Cobweb"] = cobweb(day)
        if day >= "2010":
            books["DX"] = dx_month(day[:7]).get(day, [])
        for name, rows in books.items():
            quotes = by_contract(rows)
            errors = []
            both = within = 0
            for key, values in refs.items():
                if not quotes.get(key):
                    continue
                b, a = quotes[key]
                value = sum(values) / len(values)
                errors.append(abs((a + b) / 2 - value))
                within += int(b - 1e-7 <= value <= a + 1e-7)
                if len(values) == 2:
                    both += int(abs(values[0] - b) < 1e-7 and abs(values[1] - a) < 1e-7)
            print(day, name, "requested", len(refs), "matched", len(errors))
            if len(errors) >= 2:   # no individual errors, even for a missing book
                print("exact two sides", both, "exact midpoint", sum(x < 1e-7 for x in errors),
                      "inside", within, "median abs error %.4f" % median(errors))


def monthlies():
    """Calendar rule fixed before inspecting prices. Return last trade and AM settlement."""
    choices = []
    for year in range(2003, 2014):
        for month in range(1, 13):
            day = date(year, month, 15)
            while day.weekday() != 4:   # first Friday on or after the 15th
                day += timedelta(days=1)
            if day.isoformat() in ("2003-04-18", "2008-03-21"):  # Good Friday
                day -= timedelta(days=1)
            choices.append(((day - timedelta(days=1)).isoformat(), day))
    return choices


def contribution(chain, days, hour, curve):
    """Return T times annual variance from one standard expiry, or None for no estimate."""
    # Time to the opening settlement, measured in New York calendar minutes.
    remaining = days + (9.5 - hour) / 24
    tau = remaining / 365
    # Proxy for the historical bill close. Interpolate continuous 1m and 3m rates.
    weight = max(0, min(1, (remaining - 30) / 61))
    growth = exp((curve[30] * (1 - weight) + curve[91] * weight) * tau)
    bids = {}
    mids = {}
    for k, cb, ca, pb, pa in chain:
        if k in bids or not isfinite(k) or k <= 0:
            return None
        bids[k] = {"P": pb, "C": cb}
        mids[k] = {}
        for side, b, a in [("P", pb, pa), ("C", cb, ca)]:
            if isfinite(a) and isfinite(b) and 0 <= b <= a:
                mids[k][side] = (a + b) / 2
    strikes = sorted(bids)
    paired = [k for k in strikes if len(mids[k]) == 2 and min(bids[k].values()) > 0]
    if len(paired) < 3:
        return None
    # Choose the smallest absolute call-put gap. A tie keeps the lower strike.
    anchor = min(paired, key=lambda k: abs(mids[k]["C"] - mids[k]["P"]))
    forward = anchor + growth * (mids[anchor]["C"] - mids[anchor]["P"])
    below = [k for k in strikes if k <= forward]
    if not below or below[-1] not in paired:
        return None
    k0 = below[-1]
    prices = {k0: (mids[k0]["P"] + mids[k0]["C"]) / 2}
    # Move out from the centre. Stop after two successive zero bids on one side.
    for side in ["P", "C"]:
        outward = [k for k in strikes if k > k0]
        if side == "P":
            outward = [k for k in reversed(strikes) if k < k0]
        empty = 0
        for k in outward:
            bid = bids[k][side]
            if not isfinite(bid) or bid < 0:
                return None
            if bid == 0:
                empty += 1
                if empty == 2:
                    break
            else:
                empty = 0
                if side not in mids[k]:
                    return None
                prices[k] = mids[k][side]
    used = sorted(prices)
    if used[0] >= k0 or used[-1] <= k0:
        return None
    total = 0
    for i, k in enumerate(used):
        if i == 0:
            width = used[1] - k
        elif i == len(used) - 1:
            width = k - used[i - 1]
        else:
            width = (used[i + 1] - used[i - 1]) / 2
        total += width * prices[k] / (k * k)
    variance = 2 * growth * total - (forward / k0 - 1) ** 2
    if variance <= 0:
        return None
    return remaining, variance


def index_value(day, rows, expiries, hour, curve):
    today = date.fromisoformat(day)
    # The old white paper keeps the front contract on the preceding Friday.
    relevant = [(label, (end - today).days) for label, end in expiries
                if (end - today).days >= 7]
    values = []
    for label, days in relevant[:2]:
        # The remaining five fields are strike, call bid/ask and put bid/ask.
        chain = [row[1:] for row in rows if row[0] == label]
        term = contribution(chain, days, hour, curve)
        if term is None:
            return None                    # never jump over a missing expiry
        values.append(term)
    (t1, v1), (t2, v2) = values
    w = (30 - t1) / (t2 - t1)             # can be negative in a five-week cycle
    annual = ((1 - w) * v1 + w * v2) * 365 / 30
    if annual > 0:
        return 100 * sqrt(annual)
    return None


def show(name, values):
    data = pd.read_csv("Data/08_vix/VIX_History.csv")
    data["day"] = pd.to_datetime(data.DATE, format="%m/%d/%Y").dt.strftime("%Y-%m-%d")
    # Align first, then difference. Gaps stay empty, so changes never bridge a missing day.
    hist = pd.DataFrame(index=CAL.index)
    hist["official"] = data.set_index("day").CLOSE
    hist["model"] = pd.Series(values)
    hist["prior"] = hist.official.shift(1)
    hist["next"] = hist.official.shift(-1)
    hist["dx"] = hist.model.diff()
    hist["dy"] = hist.official.diff()
    hist["error"] = (hist.official - hist.model).abs()
    both = hist.dropna(subset=["error"])
    print(name, "days level changes medianAbs p95Abs within0.50% over2 previousMAE sameMAE nextMAE")
    for year in [*sorted(set(both.index.str[:4])), "all"]:
        a = both if year == "all" else both.loc[both.index.str[:4] == year]
        b = a.dropna(subset=["prior", "next"])  # same days for all three timing tests
        errors = [(b.model - b[c]).abs().mean() for c in ["prior", "official", "next"]]
        print(year, len(a), "%.4f %.4f %.3f %.3f %.1f %d %.3f %.3f %.3f" %
              (a.model.corr(a.official), a.dx.corr(a.dy), a.error.median(), a.error.quantile(.95),
               100 * (a.error <= .5).mean(), (a.error > 2).sum(), *errors))
    # Date flags only, with no quote or price. These are diagnostic, not exclusions.
    print("largest differences by date", " ".join(both.error.nlargest(8).index))


def verify_history():
    """Optional online cross-check. Request only Cboe's public daily VIX file."""
    from io import BytesIO
    from urllib.request import urlopen

    url = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
    with urlopen(url, timeout=30) as response:
        # BytesIO lets read_csv read the download directly from memory.
        download = BytesIO(response.read())
    series = []
    for source in ["Data/08_vix/VIX_History.csv", download]:
        data = pd.read_csv(source)
        data.index = pd.to_datetime(data.DATE, format="%m/%d/%Y")
        # The index is a real date here, so both endpoint years are included.
        prices = data.CLOSE.sort_index().loc["2003":"2012"]
        assert prices.index.is_unique
        series.append(prices)
    local, online = series
    assert local.index.equals(online.index)
    print("common dates, equal closes, maximum difference",
          len(local), (local == online).sum(), (local - online).abs().max())
    dates = set(local.index.strftime("%Y-%m-%d"))
    print("extra VIX dates", sorted(dates - set(CAL.index)), "missing sessions", len(set(CAL.index) - dates))


def main():
    curve = rates()
    expiries = monthlies()
    cob, dx = {}, {}
    for month in sorted(set(CAL.index.str[:7])):
        last = dx_month(month) if month >= "2010" else {}
        for day in CAL.index[CAL.index.str[:7] == month]:
            # Fractional clock time, e.g. 16.25 for 16:15 on a normal day.
            h = int(CAL.at[day, "end"][:2])
            if day not in REPEATS:
                cob[day] = index_value(day, cobweb(day), expiries, h + .25, curve.loc[day])
            if day in last:
                dx[day] = index_value(day, last[day], expiries, h, curve.loc[day])
    show("Cobweb", cob)
    show("OptionsDX", dx)


if __name__ == "__main__":
    if sys.argv[1:] == ["--tables"]:
        tables()
    elif sys.argv[1:] == ["--verify-history"]:
        verify_history()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit("Choose --tables, --verify-history or no arguments.")
