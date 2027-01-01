"""Prepare historical inputs from the separate 1.50 strike-window build.

The calendar, rate extension and put joins are the preparation functions of
the earlier historical study. This entry point has no trading logic.
It refuses to overwrite an existing input directory.
"""

import io
import os
import sys
import tempfile

import numpy as np
import pandas as pd

sys.path.insert(0, "Code")
import s03_rates as rates
import s05_volatility as volatility
import s06_greeks as greeks

PRIVATE = "C:/Dokumente/Masterarbeit_local/test_2003-2011/alprime"
BASE = os.path.join(tempfile.gettempdir(), "trendband_rule11_20261221")
SOURCES = {}
for name, clock in [("cobweb", "once"), ("optionsdx", "30min")]:
    SOURCES[name] = {"checks": clock, "clean": BASE + "/" + name + "/clean",
                     "greeks": BASE + "/" + name + "/greeks"}

CALENDAR = "Data/12_cobweb/method/sessions.csv"        # all trading days 2003-2012: Date, Close, end (16:15 or 13:15)
FIRST_OPTIONSDX_DAY = "2010-01-04"                     # its data starts here (its own calendar has the same days)
OLD_RATES = "Data/03_treasury_bills/DGS_2002-12-31_to_2011-11-30.csv"      # T-bill rates before our four files

HALF_HOURS = ["10:00:00", "10:30:00", "11:00:00", "11:30:00", "12:00:00", "12:30:00", "13:00:00",
              "13:30:00", "14:00:00", "14:30:00", "15:00:00", "15:30:00"]
LAST_ON_SHORT_DAYS = "12:30:00"                # the last of the half-hour checks on an early-close day
DECIMALS = 6                                   # stage 2 rounds the volatility and the delta to 6 decimals

def checks_of_day(kind, end):
    """
    The checks of one trading day, as a list of times.
    kind: "once" or "30min"; end: "16:15", or "13:15" on an early-close day.
    Example: checks_of_day("30min", "13:15") -> 10:00:00, 10:30:00, ..., 12:30:00
    """

    if kind == "once":
        return [end + ":00"]
    times = []
    for time in HALF_HOURS:
        if end == "16:15" or time <= LAST_ON_SHORT_DAYS:       # the times as text sort in the order of time
            times.append(time)
    return times


def write_sessions(source):
    """
    Write the calendar of one source into PRIVATE (date, index_close, last_check, checks) and return
    all its checks as a set of texts like b"2012-03-16 16:15:00" (b = bytes, the raw text of a file).
    """

    calendar = pd.read_csv(CALENDAR, dtype={"Date": str, "end": str}, float_precision="round_trip")            # exact decimals
    kind = SOURCES[source]["checks"]
    rows = []
    wanted = set()
    for _, day in calendar.iterrows():
        if source == "optionsdx" and day["Date"] < FIRST_OPTIONSDX_DAY:
            continue
        times = checks_of_day(kind, day["end"])
        rows.append({"date": day["Date"], "index_close": day["Close"], "last_check": times[-1],      # [-1] = the last
                     "checks": len(times)})
        for time in times:
            wanted.add((day["Date"] + " " + time).encode())    # .encode() turns text into bytes

    folder = PRIVATE + "/" + source
    os.makedirs(folder, exist_ok=True)         # exist_ok=True: no error if it is there already
    pd.DataFrame(rows).to_csv(folder + "/sessions.csv", index=False)       # index=False: no pandas row numbers
    return wanted


def write_rates(source):
    """
    The four rate files of s03_rates.py, each with the older rates from December 2002 on in front.
    They go into PRIVATE/<source>/rates (a folder for each source, so that two sources can be prepared
    at the same time); s03_rates.py then reads them from there, its code is unchanged.
    """

    folder = PRIVATE + "/" + source + "/rates"
    os.makedirs(folder, exist_ok=True)
    older = pd.read_csv(OLD_RATES)
    for name in rates.FILES:                   # "DGS1MO", "DGS3MO", ...
        ours = pd.read_csv("Data/03_treasury_bills/" + name + ".csv")
        both = pd.concat([older[["observation_date", name]], ours])                # one below the other
        if both["observation_date"].duplicated().any():        # a date twice would mean overlapping files
            raise RuntimeError("a date is in both rate files: " + name)
        both.to_csv(folder + "/" + name + ".csv", index=False)
    rates.FOLDER = folder


# ----------------------------------------------------------------- step 1b: the prices of one month

def read_checks(path, wanted):
    """
    The lines of one file whose time is one of the wanted checks, as a table. The file is read
    line by line, because our own files are large and only a few of their snapshots are needed.
    """

    lines = []
    with open(path, "rb") as source:           # "rb" = read the raw bytes, which is faster than text
        lines.append(source.readline())        # the first line has the column names
        for line in source:
            if line[:19] in wanted:            # the first 19 characters are the snapshot time
                lines.append(line)
    # join puts the lines together, BytesIO makes them look like a file for pandas
    return pd.read_csv(io.BytesIO(b"".join(lines)))


def prepare_month(source, month, wanted, rates_table):
    """
    All puts of one month at the checks of this source, with their price, volatility, delta and
    delta_source. Writes PRIVATE/<source>/puts/spx_<month>.csv. Returns counts of the rows.
    """

    files = SOURCES[source]
    prices = read_checks(files["clean"] + "/spx_" + month + ".csv", wanted)        # every put with a price
    model = read_checks(files["greeks"] + "/spx_" + month + ".csv", wanted)        # only expiries with a forward
    prices = prices[prices["option_type"] == "P"]
    model = model[model["option_type"] == "P"]

    # merge works like a lookup: each price row gets the forward, volatility and delta of the
    # same put at the same check. how="left" keeps every price row, also without a match (then empty).
    key = ["quote_datetime", "root", "expiration", "strike"]
    puts = prices.merge(model[key + ["forward", "iv", "delta"]], on=key, how="left", validate="one_to_one")
    if puts["forward"].notna().sum() != len(model):            # every row with a delta must have its price
        raise RuntimeError("a put of the Greeks file has no price: " + source + " " + month)

    # where does the delta come from?
    no_forward = puts["forward"].isna().values                 # True where the expiry has no forward
    has_delta = puts["delta"].notna().values
    puts["delta_source"] = "none"                              # "none": no delta possible
    puts.loc[has_delta, "delta_source"] = "forward"            # .loc[rows, column]: only these rows change

    # the expiries without a forward: the index S in place of the forward F
    if no_forward.any():
        rows = puts[no_forward]
        S = rows["spot"].values                                # index points
        tau = np.maximum(rows["dte"].values / 365.0, 1.0 / 365.0)                  # years, at least one day
        D = np.empty(len(rows))                                # discount factor of each row, filled below
        for i in range(len(rows)):
            date = pd.Timestamp(rows["quote_datetime"].iloc[i][:10])               # .iloc = by position
            D[i] = rates.discount_factor(rates_table, date, rows["dte"].iloc[i])
        # the same two functions as stage 2, with F = S (False = these are puts)
        sigma = volatility.implied_volatility(rows["mid"].values, S, rows["strike"].values, tau, D, False)
        delta = greeks.all_greeks(S, rows["strike"].values, tau, sigma, D, False, S)["delta"]
        puts.loc[no_forward, "iv"] = np.round(sigma, DECIMALS)
        puts.loc[no_forward, "delta"] = np.round(delta, DECIMALS)
        found = no_forward & puts["delta"].notna().values      # & = "and"
        puts.loc[found, "delta_source"] = "index"

    folder = PRIVATE + "/" + source + "/puts"
    os.makedirs(folder, exist_ok=True)
    puts.to_csv(folder + "/spx_" + month + ".part", index=False)
    os.replace(folder + "/spx_" + month + ".part", folder + "/spx_" + month + ".csv")

    # .nunique() = how many different values; days = the first 10 characters of the time
    days_with_index = puts[puts["delta_source"] == "index"]["quote_datetime"].str[:10].nunique()
    counted = puts["delta_source"].value_counts()              # how often each word appears
    return {"puts": len(puts), "forward": int(counted.get("forward", 0)), "index": int(counted.get("index", 0)),
            "none": int(counted.get("none", 0)), "days_with_index": int(days_with_index)}


def prepare(source, years):
    # exist_ok=False prevents changes to a previous study's inputs.
    os.makedirs(PRIVATE + "/" + source, exist_ok=False)
    wanted = write_sessions(source)
    write_rates(source)
    rates_table = rates.load_rates()
    for year in years:
        total = {}                             # the counts of the whole year
        for number in range(1, 13):
            month = "%s-%02d" % (year, number)                 # %02d: two digits, e.g. "2012-03"
            one = prepare_month(source, month, wanted, rates_table)
            for name in one:
                total[name] = total.get(name, 0) + one[name]   # .get(name, 0): 0 if it is not there yet
        print(source, year, total)


if __name__ == "__main__":
    source = sys.argv[1]
    first = {"cobweb": 2003, "optionsdx": 2010}[source]
    prepare(source, range(first, 2013))
