"""
DOWNLOAD: the S&P 500 with dividends (Yahoo ^SP500TR) and the price index (^GSPC)
for December 2002 to January 2012, for the test on the new data

What this file is for:
    Our file Data/09_total_return/SP500TR_daily.csv (checks/fetch_sp500tr.py) starts
    on 1 December 2011. The test on the new data (2003-2011) needs the earlier years:
    for the trend signal T and as the comparison in the results. This file downloads
    them in the same way as checks/fetch_sp500tr.py and writes

        Data/09_total_return/SP500TR_daily_2002-2012.csv
            Date          the trading day in New York, e.g. 2003-01-02
            tr_close      close of the total return index ^SP500TR
            price_close   close of the price index ^GSPC
        Data/09_total_return/retrieved_2002-2012.txt   the day of the download and the addresses

    From 1 December 2002 (so that 31 December 2002 is the starting value of 2003) to
    31 January 2012, so that it overlaps our file in December 2011 and January 2012.
    The existing SP500TR_daily.csv is only read, never changed.

Checks it prints:
    1. the trading days and closes of ^GSPC against the calendar of the new data
       (Data/12_cobweb/method/sessions.csv, 2003-2012)
    2. the overlap with Data/09_total_return/SP500TR_daily.csv (December 2011, January 2012)
    3. days where the return with dividends is below the return without (should not happen)
    4. the return of each calendar year, with and without dividends

If the output file exists already, the script stops and changes nothing.
Yahoo's chart address is not an official interface and may change.

Run it from the main folder:   python checks/fetch_sp500tr_2003.py
"""

import json                                  # json reads Yahoo's answer into Python lists and dicts
import os                                    # os.path.exists checks for a file
import sys                                   # sys.exit stops the script
import urllib.request                        # urllib.request downloads a web page (part of Python itself)
from datetime import datetime, timezone, timedelta   # dates and times
import pandas as pd                          # pandas works with tables


# ---- settings ---------------------------------------------------------------------------------

out_folder = "Data/09_total_return"                          # the same folder as our file
out_file = out_folder + "/SP500TR_daily_2002-2012.csv"       # a new file, next to SP500TR_daily.csv
note_file = out_folder + "/retrieved_2002-2012.txt"
our_file = out_folder + "/SP500TR_daily.csv"                 # read only, for check 2
calendar_file = "Data/12_cobweb/method/sessions.csv"         # read only, for check 1 (columns Date, Close)

# Yahoo wants the first and last day as Unix time: seconds since 1 January 1970, UTC.
# The last day asked for is 1 February 2012, so that 31 January 2012 is included.
start_seconds = int(datetime(2002, 12, 1, tzinfo=timezone.utc).timestamp())
end_seconds = int(datetime(2012, 2, 1, tzinfo=timezone.utc).timestamp())


# ---- 0. never overwrite an earlier download ---------------------------------------------------

if os.path.exists(out_file):
    print(out_file, "exists already, nothing downloaded.")
    sys.exit()                               # stop here


# ---- 1. download, as in checks/fetch_sp500tr.py -----------------------------------------------

def address(symbol):
    """The chart address of one symbol; %5E is how a web address writes ^ ; interval=1d = one row per day."""
    return ("https://query1.finance.yahoo.com/v8/finance/chart/" + symbol
            + "?period1=" + str(start_seconds) + "&period2=" + str(end_seconds)
            + "&interval=1d&events=history")


def download(symbol):
    """Download the daily closes of one index. Gives back a table: Date (text "2003-01-02"), Close."""

    # Yahoo refuses requests that don't name a browser, so the request names a generic one
    request = urllib.request.Request(address(symbol), headers={"User-Agent": "Mozilla/5.0"})

    # "with" closes the connection at the end of the block; timeout=60 seconds
    with urllib.request.urlopen(request, timeout=60) as answer:
        data = json.load(answer)             # the whole answer as nested lists and dicts

    result = data["chart"]["result"][0]      # one entry per symbol; we asked for one

    # the days come as Unix times in UTC; adding the exchange's offset ("gmtoffset",
    # e.g. -18000 = 5 hours behind UTC in winter) gives the day in New York
    offset_seconds = result["meta"].get("gmtoffset", -14400)
    closes = result["indicators"]["quote"][0]["close"]      # None where Yahoo has no close

    dates = []
    for seconds in result["timestamp"]:
        moment = datetime.fromtimestamp(seconds, tz=timezone.utc)    # the moment, in UTC
        moment = moment + timedelta(seconds=offset_seconds)          # moved to New York time
        dates.append(str(moment.date()))                             # keep the day only, as text

    return pd.DataFrame({"Date": dates, "Close": closes})


total_return = download("%5ESP500TR").rename(columns={"Close": "tr_close"})    # with dividends
price = download("%5EGSPC").rename(columns={"Close": "price_close"})           # without

# side by side, matched by Date; how="outer" keeps a day even if only one index has it
table = pd.merge(total_return, price, on="Date", how="outer")
table = table.sort_values("Date").reset_index(drop=True)     # date order, rows renumbered 0, 1, 2, ...


# ---- 2. save it ---------------------------------------------------------------------------------

table.to_csv(out_file, index=False)          # index=False: no row numbers in the file

today = datetime.now().date()                # the day of the download, on this computer's clock
with open(note_file, "w") as note:           # "w": write a new file
    note.write("Retrieved on " + str(today) + " by checks/fetch_sp500tr_2003.py\n")
    note.write(address("%5ESP500TR") + "\n")
    note.write(address("%5EGSPC") + "\n")

print("Retrieved on", today, "->", out_file)
print("rows", len(table), "| from", table["Date"].iloc[0], "to", table["Date"].iloc[-1],
      "| missing tr_close", int(table["tr_close"].isna().sum()),
      "| missing price_close", int(table["price_close"].isna().sum()))
print()


# ---- 3. check 1: trading days and closes against the calendar of the new data --------------------

calendar = pd.read_csv(calendar_file)        # 2,517 sessions 2003-2012 with the index close

calendar_close = {}                          # close by date, e.g. {"2003-01-02": 909.03, ...}
for i in range(len(calendar)):
    calendar_close[calendar["Date"][i]] = calendar["Close"][i]

new_close = {}                               # the downloaded ^GSPC close by date, 2003 to 2011
for i in range(len(table)):
    day = table["Date"][i]
    if "2003-01-01" <= day <= "2011-12-31":  # dates as text compare in calendar order
        new_close[day] = table["price_close"][i]

only_new = []                                # days in the download but not in the calendar
for day in new_close:
    if day not in calendar_close:
        only_new.append(day)
only_calendar = []                           # days in the calendar (to 2011) but not in the download
for day in calendar_close:
    if day <= "2011-12-31" and day not in new_close:
        only_calendar.append(day)

largest = 0.0                                # the largest difference in the close
for day in new_close:
    if day in calendar_close:
        difference = abs(new_close[day] - calendar_close[day])
        if difference > largest:             # a missing close (NaN) is never larger, so it is skipped
            largest = difference

print("Check 1: ^GSPC against the calendar of the new data, 2003-2011")
print("  days only in the download:", len(only_new), only_new[:5])
print("  days only in the calendar:", len(only_calendar), only_calendar[:5])
print("  largest difference in the close (index points):", round(largest, 6))
print()


# ---- 4. check 2: the overlap with our existing file (December 2011, January 2012) ----------------

ours = pd.read_csv(our_file)                 # only read

ours_tr = {}                                 # our tr_close by date
for i in range(len(ours)):
    ours_tr[ours["Date"][i]] = ours["tr_close"][i]

common = 0
largest_relative = 0.0                       # the largest difference, as a share of the level
for i in range(len(table)):
    day = table["Date"][i]
    if day in ours_tr:
        common = common + 1
        relative = abs(table["tr_close"][i] / ours_tr[day] - 1)
        if relative > largest_relative:
            largest_relative = relative

print("Check 2: overlap with", our_file)
print("  common days:", common, "| largest difference of tr_close:", round(100 * largest_relative, 6), "%")
print()


# ---- 5. check 3: the return with dividends should never be below the return without -----------

complete = table[table["tr_close"].notna() & table["price_close"].notna()]    # & = "and"
complete = complete.reset_index(drop=True)  # renumber so that row i-1 is the day before

negative = 0                                 # days where the dividend part is below zero
for i in range(1, len(complete)):
    tr_return = complete["tr_close"][i] / complete["tr_close"][i - 1] - 1
    price_return = complete["price_close"][i] / complete["price_close"][i - 1] - 1
    if tr_return - price_return < -1e-6:
        negative = negative + 1
print("Check 3: days where the return with dividends is below the return without:",
      negative, "of", len(complete) - 1)
print()


# ---- 6. check 4: the return of each calendar year ------------------------------------------------

last_tr = {}                                 # the last close of each year
last_price = {}
for i in range(len(complete)):
    year = int(complete["Date"][i][:4])      # the first four characters: the year
    last_tr[year] = complete["tr_close"][i]  # rows are in date order, so the last one seen wins
    last_price[year] = complete["price_close"][i]

print("Check 4: return of each calendar year (per cent), to compare with S&P Dow Jones Indices")
print("  year   with dividends   without   dividends")
for year in range(2003, 2012):
    tr_return = last_tr[year] / last_tr[year - 1] - 1
    price_return = last_price[year] / last_price[year - 1] - 1
    print("  %d     %+7.2f        %+7.2f     %5.2f" % (year, 100 * tr_return, 100 * price_return,
                                                     100 * (tr_return - price_return)))
