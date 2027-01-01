"""
THE NEW AT-THE-MONEY VOLATILITY

What this file is for:
    The rules of the Alprime Strategy now use the index (spot) and not the forward. The volatility sigma
    of an expiry is the implied volatility of the put whose strike is nearest to the index:

      - only puts with a middle price, a volatility and a delta made with a forward
      - if two strikes are equally near: the lower one
      - a put with a broken quote is left out, the next nearest strike is taken
      - if the strike is more than 2% of the index away from it: no sigma for this expiry at this check

    From these sigmas come the 30-day volatility of every day and the stress threshold.

The broken-quote test (section 9): the quote is compared with the same put at the check before (the snapshot
    at the stock close is never a check). If the put had no quote there, or was tested there and found broken, with the
    check before that one, and no further back. Broken = its volatility moved by more than 3 points AND its
    bid-ask spread is more than 3 times as wide AND it became wider by more than its middle price moved.
    "Tested there" means here: tested in this same search.

The steps:
    1. extract : reads one month of prices and keeps, for every expiry and check, the five nearest puts with
                 their quotes one and two checks before. For the Cboe data it also collects the puts of the
                 expiries without a forward and works out their volatility and delta with the index in place of the
                 forward (section 10: only for a position we hold, never for an opening).
    2. select  : goes through all checks in the order of time and picks the put (this has to be done in order,
                 because the test needs to know what was broken at the check before).
    3. daily   : the 30-day volatility of every day and the threshold (80th percentile of the 252 values before).

Where things go (data licence): the quotes of step 1 into C:/Dokumente/Masterarbeit_local/spot (this computer only).
    The volatilities of cobweb and optionsdx into their own data folders (never copied to iCloud), those of the Cboe
    data to Data/13_atm_vol_spot.csv and Data/14_vol30_spot.csv. It prints only counts.

HOW TO RUN IT (from the main folder)
    python -B Backtests/Alprime_Strategy/work/spot/make_volatility.py extract cboe 2012 2015     (years from, to)
    python -B Backtests/Alprime_Strategy/work/spot/make_volatility.py select cboe
    The same with cobweb (2003 2012) and optionsdx (2010 2012). A month that is already done is skipped.
    If select names months in which five puts were not enough:
    python -B Backtests/Alprime_Strategy/work/spot/make_volatility.py again cboe 2022-10 2020-03
"""

import os
import sys

import numpy as np
import pandas as pd

WORDS = sys.argv[1:]                           # what was typed after the file name

sys.path.insert(0, "Code")                                       # for s05_volatility.py
import s03_rates as rates                      # the T-bill rates
import s05_volatility as volatility            # price -> implied volatility
import s06_greeks as greeks                    # implied volatility -> delta


# ----------------------------------------------------------------- settings

LOCAL = "C:/Dokumente/Masterarbeit_local/"     # outside the project: quotes stay on this computer
WORK = LOCAL + "spot/"                         # the files of this study
OLD_DATA = LOCAL + "test_2003-2011/alprime/"   # the prepared puts of cobweb and optionsdx (21 December)

# For each source: the folder of the puts, the time of the daily value, and the two files this script writes
SOURCES = {
    "cboe": {"puts": "Data/04_greeks", "daily": "15:45:00",
             "atm": "Data/13_atm_vol_spot.csv", "vol30": "Data/14_vol30_spot.csv"},
    "cobweb": {"puts": OLD_DATA + "cobweb/puts", "daily": "16:15:00",
               "atm": "Data/12_cobweb/atm_vol_spot.csv", "vol30": "Data/12_cobweb/vol30_spot.csv"},
    "optionsdx": {"puts": OLD_DATA + "optionsdx/puts", "daily": "15:30:00",
                  "atm": "Data/11_optionsdx/atm_vol_spot.csv", "vol30": "Data/11_optionsdx/vol30_spot.csv"},
}
CLEAN = "Data/02_clean"                        # Cboe: all prices, also of the expiries without a forward

LIMIT = 0.02                                   # the strike at most 2% of the index away from the index
HOW_MANY = 5                                   # so many of the nearest puts are kept. If all of them are broken, select names the
                                               # month, and "again" reads it once more with all puts up to the limit of 2%
ALL_PUTS = 10_000                              # more than an expiry can have: keeps all of them
NEAR = 0.16                                    # quotes of puts up to 16% away are kept for the comparison with earlier checks

BROKEN_VOL_JUMP = 0.03                         # the broken-quote test, the same limits as in the backtest
BROKEN_WIDTH_RATIO = 3

TARGET_DAYS = 30                               # the 30-day volatility
WINDOW = 252                                   # daily values before a day, for the threshold
PERCENTILE = 80                                # percent

ROWS_AT_ONCE = 1_500_000                       # large files are read in pieces of this many rows (memory)
DECIMALS = 6                                   # stage 2 rounds volatility and delta to 6 decimals
SLICE = ["quote_datetime", "root", "expiration"]                 # these three name one expiry at one check


# ----------------------------------------------------------------- step 1: read one month

def is_check(times, last_time):
    """
    True for every snapshot that is a check, so not the one at the stock close.
    times: the snapshots as text. last_time: dictionary date -> last snapshot of that day, "16:15:00" or "13:15:00".
    """

    closes = {}                                # date -> time of the stock close
    for date in last_time:
        closes[date] = "16:00:00"
        if last_time[date] == "13:15:00":      # an early-close day
            closes[date] = "13:00:00"
    answer = []
    for when in times:
        answer.append(when[11:] != closes[when[:10]])            # when[11:] = the time, when[:10] = the date
    return np.array(answer)


def read_near_puts(source, month):
    """
    The puts of one month that are at most 16% away from the index and have a price, a volatility and a delta made with
    the forward. Also all snapshots of the month, and (Cboe) all expiries that are in the file.
    """

    columns = SLICE + ["dte", "strike", "option_type", "bid", "ask", "mid", "spot", "forward", "iv", "delta"]
    if source != "cboe":
        columns.append("delta_source")         # the prepared files say how the delta was made
    pieces = []
    snapshots = set()
    expiries = []
    path = SOURCES[source]["puts"] + "/spx_" + month + ".csv"
    # chunksize: the file comes in pieces, so it never fills the memory
    for piece in pd.read_csv(path, usecols=columns, chunksize=ROWS_AT_ONCE):
        snapshots.update(piece["quote_datetime"].unique())
        if source == "cboe":
            expiries.append(piece[SLICE].drop_duplicates())      # every expiry and check only once
        near = (piece["strike"] / piece["spot"] - 1.0).abs() <= NEAR
        usable = (piece["option_type"] == "P") & near & piece["mid"].notna() & piece["iv"].notna() & piece["delta"].notna()
        if source != "cboe":
            usable = usable & (piece["delta_source"] == "forward")
        pieces.append(piece[usable].drop(columns=["option_type"]))
    puts = pd.concat(pieces, ignore_index=True)                  # the pieces one under the other, numbered again
    if source == "cboe":
        expiries = pd.concat(expiries).drop_duplicates()
    return puts, sorted(snapshots), expiries


def add_earlier_quotes(chosen, puts):
    """
    Add to every row of `chosen` the quote of the same put one check before (bid1, ask1, iv1) and two checks before
    (bid2, ask2, iv2), empty where there is none. The column "check" numbers the checks 0, 1, 2, ...
    """

    contract = ["root", "expiration", "strike"]
    for back in [1, 2]:
        earlier = puts[contract + ["check", "bid", "ask", "iv"]].copy()
        earlier["check"] = earlier["check"] + back               # so it meets the row of the later check
        names = {"bid": "bid%d" % back, "ask": "ask%d" % back, "iv": "iv%d" % back}
        earlier = earlier.rename(columns=names)
        # merge works like a lookup. how="left": every row of chosen stays, also without a match
        chosen = chosen.merge(earlier, on=contract + ["check"], how="left", validate="many_to_one")
    return chosen


def puts_without_forward(month, expiries, rates_table):
    """
    Cboe only: the puts of the expiries that have prices (Data/02_clean) but no forward (they are not in
    Data/04_greeks). Their volatility and delta are worked out with the index S in place of the forward F,
    with the same functions as stage 2 (as in ../test_2003-2011/run_old_data.py).
    """

    columns = SLICE + ["dte", "strike", "option_type", "bid", "ask", "mid", "spot"]
    known = expiries.copy()
    known["has_forward"] = True
    found = []
    for piece in pd.read_csv(CLEAN + "/spx_" + month + ".csv", usecols=columns, chunksize=ROWS_AT_ONCE):
        here = piece[SLICE].drop_duplicates()
        here = here.merge(known, on=SLICE, how="left")
        missing = here[here["has_forward"].isna()][SLICE]        # the expiries that are not in the other file
        if len(missing) > 0:
            found.append(piece[piece["option_type"] == "P"].merge(missing, on=SLICE, how="inner"))
    if len(found) == 0:
        return pd.DataFrame(columns=columns + ["iv", "delta"])
    rows = pd.concat(found, ignore_index=True)
    if len(rows) == 0:                         # such expiries had calls only
        return pd.DataFrame(columns=columns + ["iv", "delta"])

    S = rows["spot"].values                    # index points
    tau = np.maximum(rows["dte"].values / 365.0, 1.0 / 365.0)    # years, at least one day
    D = np.empty(len(rows))                    # the discount factor of each row
    remembered = {}                            # (date, days) -> discount factor, so each is worked out only once
    for i in range(len(rows)):
        key = (rows["quote_datetime"].iloc[i][:10], int(rows["dte"].iloc[i]))      # .iloc = by position
        if key not in remembered:
            remembered[key] = rates.discount_factor(rates_table, pd.Timestamp(key[0]), key[1])
        D[i] = remembered[key]
    # False = these are puts
    sigma = volatility.implied_volatility(rows["mid"].values, S, rows["strike"].values, tau, D, False)
    delta = greeks.all_greeks(S, rows["strike"].values, tau, sigma, D, False, S)["delta"]
    rows["iv"] = np.round(sigma, DECIMALS)
    rows["delta"] = np.round(delta, DECIMALS)
    return rows


def extract_month(source, month, rates_table, how_many=HOW_MANY):
    """Step 1 for one month. Writes its files into WORK and prints counts. how_many: so many of the nearest puts are kept."""

    folder = WORK + "near/" + source + "/"
    os.makedirs(folder, exist_ok=True)         # exist_ok=True: no error if it is there already
    target = folder + month + ".pkl"           # .pkl = a pandas table as a file, only for this computer
    if os.path.exists(target):
        return

    puts, snapshots, expiries = read_near_puts(source, month)

    # number the checks of the month: 0, 1, 2, ...
    last_time = {}
    for when in snapshots:                     # sorted by time, so the last one of a day stays
        last_time[when[:10]] = when[11:]
    keep = is_check(snapshots, last_time)
    checks = []
    for i in range(len(snapshots)):
        if keep[i]:
            checks.append(snapshots[i])
    number_of = {}
    for i in range(len(checks)):
        number_of[checks[i]] = i
    puts["check"] = puts["quote_datetime"].map(number_of)        # .map = look every time up in the dictionary
    puts = puts[puts["check"].notna()].copy()                    # drops the snapshots at the stock close
    puts["check"] = puts["check"].astype(int)

    # the five nearest puts of every expiry and check
    puts["away"] = (puts["strike"] - puts["spot"]).abs()         # index points
    # sorted by check and expiry, then by distance, then by strike: on a tie the lower strike comes first
    puts = puts.sort_values(["check", "root", "expiration", "away", "strike"])
    # cumcount numbers the rows inside each group 0, 1, 2, ...: 0 = the nearest put
    puts["place"] = puts.groupby(["check", "root", "expiration"]).cumcount()
    chosen = puts[(puts["place"] < how_many) & (puts["away"] <= LIMIT * puts["spot"])]
    chosen = add_earlier_quotes(chosen, puts)
    chosen = chosen.sort_values(["check", "root", "expiration", "place"])

    # the quotes of the last two checks: the first checks of the next month need them
    tail = puts[puts["check"] >= len(checks) - 2][["check", "root", "expiration", "strike", "bid", "ask", "iv"]]

    count = 0
    if source == "cboe":
        rows = puts_without_forward(month, expiries, rates_table)
        os.makedirs(WORK + "index_puts", exist_ok=True)
        rows.to_csv(WORK + "index_puts/spx_" + month + ".csv", index=False)        # index=False: no row numbers
        count = len(rows)

    # one file with three things: the checks, the nearest puts and the tail (a dictionary, saved by pandas)
    pd.to_pickle({"checks": checks, "chosen": chosen, "tail": tail, "how_many": how_many}, target + ".part")
    os.replace(target + ".part", target)       # only a complete file gets the final name
    print(source, month, "| checks", len(checks), "| nearest puts kept", len(chosen), "| puts without a forward", count, flush=True)


def extract(source, first_year, last_year):
    """Step 1 for all months of the given years that exist."""

    rates_table = rates.load_rates()           # only used for the Cboe data, from December 2011 on
    for year in range(int(first_year), int(last_year) + 1):      # range stops one before its end
        for number in range(1, 13):
            month = "%d-%02d" % (year, number)                   # %02d: two digits, e.g. "2012-03"
            if os.path.exists(SOURCES[source]["puts"] + "/spx_" + month + ".csv"):
                extract_month(source, month, rates_table)


# ----------------------------------------------------------------- step 2: pick the put

def is_broken(bid, ask, iv, bid_before, ask_before, iv_before):
    """The broken-quote test of the backtest (test_quote) for one put. All three conditions must hold."""

    width = ask - bid
    width_before = ask_before - bid_before
    moved = abs((bid + ask) / 2 - (bid_before + ask_before) / 2)
    return (abs(iv - iv_before) > BROKEN_VOL_JUMP and width / width_before > BROKEN_WIDTH_RATIO
            and width - width_before > moved)


def fill_from_last_month(chosen, tail, last_check):
    """
    The first two checks of a month: their earlier quotes are in the month before.
    tail: the quotes of its last two checks, last_check: the number of its last check.
    """

    quotes = {}                                # (checks back from the end, root, expiry, strike) -> (bid, ask, iv)
    for row in tail.itertuples():              # one row at a time
        quotes[(last_check - row.check, row.root, row.expiration, row.strike)] = (row.bid, row.ask, row.iv)
    first = chosen["check"].values < 2
    for place in np.nonzero(first)[0]:         # the positions of the rows of check 0 and 1
        row = chosen.iloc[place]
        for back in [1, 2]:
            behind = back - row["check"] - 1   # 0 = the last check of the month before, 1 = the one before it
            if behind < 0:                     # this earlier check is in the same month: already there
                continue
            quote = quotes.get((behind, row["root"], row["expiration"], row["strike"]))
            if quote is not None:
                for name, value in zip(["bid", "ask", "iv"], quote):
                    chosen.iat[place, chosen.columns.get_loc(name + str(back))] = value    # .iat = one cell, by position
    return chosen


def select(source):
    """Steps 2 and 3 for one source: the volatility of every expiry at every check, then the daily values."""

    folder = WORK + "near/" + source + "/"
    months = []
    for file in sorted(os.listdir(folder)):
        if file.endswith(".pkl"):
            months.append(file[:-4])           # without ".pkl"

    results = []                               # one row for each expiry and check with a volatility
    status_before = {}                         # (root, expiry, strike) -> broken? of the puts tested at the check before
    tail = None
    last_check = 0
    broken_count = 0                           # puts left out because of a broken quote
    without = 0                                # expiries of a check whose near puts were all broken
    not_enough = {}                            # month -> how often all five kept puts were broken
    for month in months:
        data = pd.read_pickle(folder + month + ".pkl")
        chosen = data["chosen"].reset_index(drop=True)           # rows numbered 0, 1, 2, ...
        if tail is not None:
            chosen = fill_from_last_month(chosen, tail, last_check)

        check_now = 0                          # the check we are in
        status_now = {}                        # what was tested at it
        done = None                            # the expiry (check, root, date) that already has its volatility
        open_expiry = None                     # the expiry we are looking at, without a volatility so far
        for row in chosen.itertuples():
            while row.check > check_now:       # a later check begins (a check without any near put is passed, too)
                status_before = status_now
                status_now = {}
                check_now = check_now + 1
            expiry = (row.check, row.root, row.expiration)
            if expiry == done:                 # this expiry has its volatility: skip its other puts
                continue
            if open_expiry is not None and open_expiry != expiry and open_expiry != done:
                without = without + 1          # all its puts were broken
            open_expiry = expiry

            # which earlier quote to compare with
            put = (row.root, row.expiration, row.strike)
            before = None
            if not np.isnan(row.bid1) and not status_before.get(put, False):
                before = (row.bid1, row.ask1, row.iv1)
            elif not np.isnan(row.bid2):
                before = (row.bid2, row.ask2, row.iv2)
            broken = False                     # nothing to compare with: not tested
            if before is not None:
                broken = is_broken(row.bid, row.ask, row.iv, before[0], before[1], before[2])
            status_now[put] = broken
            if broken:
                broken_count = broken_count + 1
                # was this the last put that was kept, although there may be more up to the limit?
                # (.get: files written before "again" existed do not have the entry how_many)
                if row.place == data.get("how_many", HOW_MANY) - 1:
                    not_enough[month] = not_enough.get(month, 0) + 1
                continue                       # the next nearest put

            done = expiry
            results.append((row.quote_datetime, row.root, row.expiration, row.dte, row.forward, row.iv, row.strike, row.spot))
        # go on to the end of the month, so the status belongs to the last check
        while check_now < len(data["checks"]) - 1:
            status_before = status_now
            status_now = {}
            check_now = check_now + 1
        status_before = status_now             # the first check of the next month looks back at it
        tail = data["tail"]
        last_check = len(data["checks"]) - 1

    if len(not_enough) > 0:                    # nothing is written: these months have to be read again first
        print(source, "| five puts were not enough in:", not_enough)
        return

    names = ["quote_datetime", "root", "expiration", "dte", "forward", "atm_iv", "strike", "spot"]
    table = pd.DataFrame(results, columns=names)
    table.to_csv(SOURCES[source]["atm"], index=False)
    away = (table["strike"] / table["spot"] - 1.0).abs()
    print(source, "| months", len(months), "| expiries with a volatility", len(table), "| puts left out as broken", broken_count,
          "| expiries without one because all were broken", without)
    print("   distance of the strike from the index: median %.3f%%, largest %.3f%%" % (100 * away.median(), 100 * away.max()))
    daily_values(source, table)


# ----------------------------------------------------------------- step 3: the daily values and the threshold

def thirty_day_volatility(expiries, vols):
    """
    The 30-day volatility from the expiries of one check, sorted by days (as in s09_vol_series.py).
    Total variance = sigma^2 * tau, a straight line between the two expiries around 30 days.
    np.nan (an empty number) if all expiries are on one side of 30 days.
    """

    if expiries.min() > TARGET_DAYS or expiries.max() < TARGET_DAYS:
        return np.nan
    taus = expiries / 365.0
    variance = np.interp(TARGET_DAYS / 365.0, taus, (vols ** 2) * taus)
    return float(np.sqrt(variance / (TARGET_DAYS / 365.0)))


def daily_values(source, table):
    """Write the table of the daily 30-day volatility with its threshold, and compare it with the old series."""

    at_time = table[table["quote_datetime"].str[11:] == SOURCES[source]["daily"]].copy()
    at_time["date"] = at_time["quote_datetime"].str[:10]
    rows = []
    for date, one_day in at_time.groupby("date"):                # one small table for each day
        mean = one_day.groupby("dte", as_index=False)["atm_iv"].mean()             # the same days left: averaged
        mean = mean.sort_values("dte")
        value = thirty_day_volatility(mean["dte"].values, mean["atm_iv"].values)
        if not np.isnan(value):                # only real values count
            rows.append({"date": date, "vol30": value})
    series = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)

    thresholds = []
    for i in range(len(series)):
        if i < WINDOW:                         # fewer than 252 values before this day
            thresholds.append(np.nan)
        else:
            past = series["vol30"].values[i - WINDOW:i]          # the 252 values before, this day not included
            thresholds.append(np.percentile(past, PERCENTILE))
    series["threshold"] = thresholds
    series["stress"] = series["vol30"] > series["threshold"]     # False where there is no threshold
    series.to_csv(SOURCES[source]["vol30"], index=False)

    old_file = {"cboe": "Data/06_vol30.csv", "cobweb": "Data/12_cobweb/vol30.csv", "optionsdx": "Data/11_optionsdx/vol30.csv"}[source]
    # An earlier volatility series is only needed for this optional comparison.
    if not os.path.isfile(old_file):
        print("Daily 30-day volatilities:", len(series))
        return
    old = pd.read_csv(old_file)
    both = series.merge(old, on="date", suffixes=("", "_old"))
    gap = 100 * (both["vol30"] - both["vol30_old"])              # volatility points
    first = series[series["threshold"].notna()]["date"].iloc[0]
    print("   days with a 30-day volatility:", len(series), "(before", len(old), ") | first threshold", first)
    print("   new minus old, volatility points: average %.2f, median %.2f, largest %.2f | correlation %.4f"
          % (gap.mean(), gap.median(), gap.abs().max(), both["vol30"].corr(both["vol30_old"])))
    has_both = both["threshold"].notna() & both["threshold_old"].notna()
    same = (both["stress"] == both["stress_old"].astype(bool))[has_both]
    print("   stress days: new %d, old %d, the same on %.1f%% of the days" % (both["stress"][has_both].sum(),
          both["stress_old"].astype(bool)[has_both].sum(), 100 * same.mean()))


# ----------------------------------------------------------------- what was typed

if __name__ == "__main__":                     # only when this file is started directly
    if WORDS[0] == "extract":
        extract(WORDS[1], WORDS[2], WORDS[3])
    elif WORDS[0] == "again":
        for one_month in WORDS[2:]:
            os.remove(WORK + "near/" + WORDS[1] + "/" + one_month + ".pkl")        # only the file of this script
            extract_month(WORDS[1], one_month, rates.load_rates(), ALL_PUTS)
    elif WORDS[0] == "select":
        select(WORDS[1])
    else:
        print("unknown word:", WORDS[0])
