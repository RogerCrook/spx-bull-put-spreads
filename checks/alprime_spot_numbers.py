"""
CHECK: the numbers of the thesis about Alprime's strategy, version with spot (24 December 2026).

What this file is for:
    It reads the finished runs of the strategy (Backtests/Alprime_Strategy/work/spot/) and prints the numbers of
    the data, methodology and results sections, including the footnotes.

    The eight runs, each at mid and at f = 0.25, each from $10M:
        2003-2011   cobweb data, one check a day
        2010-2012   optionsdx data, a check every 30 minutes. The thesis reports only its first two years
        2012-2019   Cboe data, a check every 15 minutes
        2020-2026   the same

The formulas (V = value of the account at the end of a day, r = return of a day, N = number of days):
    r             = V(today) / V(day before) - 1, on the first day V(day before) = $10M
    growth a year = (V(end) / V(start)) ** (252 / N) - 1
    volatility    = sample standard deviation of r * sqrt(252)
    Sharpe ratio  = (average r - average T-bill return) * 252 / volatility
    largest fall  = the largest drop of V below its highest value so far, in % of that value
    crash loss    = the most the position can still lose (margin + open profit) / V
    cost          = profit of all positions at the middle prices minus their profit at the traded prices

Data licence: it prints only counts, sums, averages and ranges, never a quote or a single trade.
It only reads. The trades are on this computer only (C:/Dokumente/Masterarbeit_local).

HOW TO RUN IT (from the main folder, about a minute)
    python -B checks/alprime_spot_numbers.py
"""

import math                                    # square root

import pandas as pd                            # reads the CSV files as tables


# ----------------------------------------------------------------- settings

RESULTS = "Backtests/Alprime_Strategy/work/spot/results/"        # daily account values and counts
LOCAL_RUNS = "C:/Dokumente/Masterarbeit_local/spot/runs/"        # the closed positions and the logs, this computer only

# name in the printout -> the ending of the file names
RUNS = {
    "2003-2011": "cobweb_2003-2011",
    "2010-2012": "optionsdx_2010-2012",
    "2012-2019": "cboe_2012-2019",
    "2020-2026": "cboe_2020-2026",
}
FILLS = ["mid", "f025"]                        # the two fills, as in the file names

# the S&P 500 with dividends, two files: the older years and the years from December 2011
INDEX_FILES = ["Data/09_total_return/SP500TR_daily_2002-2012.csv", "Data/09_total_return/SP500TR_daily.csv"]

# name of the data -> (volatility of every expiry and check, daily 30-day volatility with its threshold)
VOLATILITY_FILES = {
    "Cboe": ["Data/13_atm_vol_spot.csv", "Data/14_vol30_spot.csv"],
    "cobweb": ["Data/12_cobweb/atm_vol_spot.csv", "Data/12_cobweb/vol30_spot.csv"],
    "optionsdx": ["Data/11_optionsdx/atm_vol_spot.csv", "Data/11_optionsdx/vol30_spot.csv"],
}

VIX_FILE = "Data/08_vix/VIX_History.csv"       # Cboe's file: DATE as month/day/year, then OPEN, HIGH, LOW, CLOSE

START = 10_000_000.0                           # dollars, the capital at the start of every run
YEAR = 252                                     # trading days of a year
TARGET_DELTA = 0.3                             # the entry delta
WIDEST_GAP = 0.135                             # the widest gap after a loss, a share of the index
TINY = 1e-9                                    # two numbers closer than this are the same


# ----------------------------------------------------------------- read

def read_account(version, run, fill):
    """
    The daily values of one run, one row for each trading day.
    version: "exp" (the strategy) or "simple" (the comparison with S * (1 - sigma * sqrt(tau))).
    """

    table = pd.read_csv(RESULTS + version + "/equity_" + run + "_" + fill + ".csv")
    days = pd.DataFrame()                      # a new, empty table
    days["date"] = table["date"]               # text like "2012-01-03"
    days["value"] = START + table["total_pnl"]                   # V, dollars
    # .shift(1) moves the column down by one row, so every day gets the value of the day before.
    # The first day has none, there fillna puts the $10M.
    before = days["value"].shift(1).fillna(START)
    days["return"] = days["value"] / before - 1                  # r, a fraction
    days["bill"] = table["interest_today"] / table["interest_base"]            # the T-bill return of the day
    days["crash"] = (table["margin"] + table["unrealised"]) / days["value"]    # the crash loss, a fraction
    days["no value"] = table["value_missing"]  # 1 if the position had no valid value at the last check of the day
    days["held"] = table["margin"] > 0         # True if a position is open at the end of the day
    return days


def read_index():
    """The S&P 500 with dividends: a dictionary date -> return of that day."""

    closes = {}                                # date -> close with dividends
    for file in INDEX_FILES:
        table = pd.read_csv(file)
        for date, close in zip(table["Date"], table["tr_close"]):              # zip: go through both columns together
            closes[date[:10]] = float(close)
    returns = {}
    before = None                              # the close of the trading day before
    for date in sorted(closes):                # text like "2012-01-03" sorts in the order of time
        if before is not None:
            returns[date] = closes[date] / before - 1
        before = closes[date]
    return returns


# ----------------------------------------------------------------- the measures

def measures(dates, returns, bills):
    """
    All measures of one list of days. dates, returns and bills are lists of the same length.
    Returns a dictionary. The path starts at $10M.
    """

    count = len(returns)                       # N
    value = START
    highest = START                            # the highest value so far
    highest_date = "start"
    worst = 0.0                                # the largest fall so far, a negative fraction
    worst_from = ""
    worst_to = ""
    bill_value = 1.0                           # one dollar in T-bills
    for i in range(count):
        value = value * (1 + returns[i])
        bill_value = bill_value * (1 + bills[i])
        if value > highest:                    # a new high
            highest = value
            highest_date = dates[i]
        fall = value / highest - 1
        if fall < worst:
            worst = fall
            worst_from = highest_date
            worst_to = dates[i]

    mean_return = sum(returns) / count
    mean_bill = sum(bills) / count
    squares = 0.0                              # the sum of (r - mean)^2
    for one in returns:
        squares = squares + (one - mean_return) ** 2
    volatility = math.sqrt(squares / (count - 1)) * math.sqrt(YEAR)            # sample standard deviation, a year
    return {
        "days": count,
        "end": value / 1e6,                                      # million dollars
        "growth": 100 * ((value / START) ** (YEAR / count) - 1),               # % a year
        "volatility": 100 * volatility,                          # % a year
        "sharpe": (mean_return - mean_bill) * YEAR / volatility if volatility else math.nan,
        "fall": 100 * worst, "from": worst_from, "to": worst_to,
        "bills": 100 * (bill_value ** (YEAR / count) - 1),       # % a year
    }


def print_measures(name, result):
    """One line with the measures of one run or of the index."""

    print("  %-22s days %d | end %.2f M | growth %.2f%% | volatility %.2f%% | Sharpe %.2f | largest fall %.1f%% (%s to %s) | T-bills %.2f%%"
          % (name, result["days"], result["end"], result["growth"], result["volatility"], result["sharpe"],
             result["fall"], result["from"], result["to"], result["bills"]))


def print_period(run, first, last, index):
    """
    The results of one run between two dates (both included), at both fills, next to the S&P 500 on the same days.
    Example: print_period("cobweb_2003-2011", "2010-01-01", "2011-12-31", index) = only these two years.
    """

    print("\n", run, first, "to", last)
    for fill in FILLS:
        days = read_account("exp", run, fill)
        # a True/False column: True on the days between the two dates. & means "and"
        inside = (days["date"] >= first) & (days["date"] <= last)
        part = days[inside]                    # keeps only the rows with True
        dates = list(part["date"])
        print_measures("strategy " + fill, measures(dates, list(part["return"]), list(part["bill"])))
        row = part["crash"].idxmax()           # the label of the row with the highest crash loss
        print("     crash loss: average %.1f%%, highest %.1f%% on %s, days above 40%%: %d | days without a position at the end: %d | days without a valid value: %d"
              % (100 * part["crash"].mean(), 100 * part["crash"].max(), part["date"][row], (part["crash"] > 0.40).sum(),
                 (part["held"] == False).sum(), part["no value"].sum()))
        if fill == "mid":                      # the index is the same for both fills
            index_returns = []
            for date in dates:
                index_returns.append(index[date])
            print_measures("S&P 500", measures(dates, index_returns, list(part["bill"])))
            print("     first and last day:", dates[0], dates[-1])


# ----------------------------------------------------------------- the positions

def read_positions(version, run, fill):
    """The closed positions of one run, one row for each."""

    return pd.read_csv(LOCAL_RUNS + "trades_" + version + "_" + run + "_" + fill + ".csv")


def print_positions(run, fill, first, last):
    """Counts and sums of the positions that were closed between two dates (both included)."""

    table = read_positions("exp", run, fill)
    closed = table["exit_time"].str[:10]       # the first 10 characters: the date
    table = table[(closed >= first) & (closed <= last)]
    deficit = table["deficit_at_entry"] > 0    # True for an entry with a deficit
    widest = (table["gap_used"] - WIDEST_GAP).abs() < 1e-6       # True for the widest gap
    cost = table["spread_cost"].sum() * 100 / 1e6                # index points * 100 dollars, in million dollars

    days = read_account("exp", run, fill)
    days = days[(days["date"] >= first) & (days["date"] <= last)]
    years = len(days) / YEAR
    cost_share = 100 * cost * 1e6 / days["value"].mean() / years               # % of the average value a year

    reasons = {"profit": 0, "loss": 0, "gamma": 0, "settled": 0}
    for reason in table["reason"]:
        reasons[reason] = reasons[reason] + 1
    print("  %s %s, %s to %s: closed %d | profit / loss / gamma / settled %d / %d / %d / %d | in stress %d | with a deficit %d, widest gap %d | cost %.2f M = %.2f%% a year"
          % (run, fill, first[:4], last[:4], len(table), reasons["profit"], reasons["loss"], reasons["gamma"], reasons["settled"],
             (table["stress"] == True).sum(), deficit.sum(), (deficit & widest).sum(), cost, cost_share))


def print_ranges():
    """Ranges over all positions of the eight runs together."""

    tables = []
    for run in RUNS.values():
        for fill in FILLS:
            tables.append(read_positions("exp", run, fill))
    table = pd.concat(tables)                  # one table under the other
    margin = table["margin"] / table["capital_at_entry"]
    deficit = table["deficit_at_entry"] > 0
    widest = (table["gap_used"] - WIDEST_GAP).abs() < 1e-6

    lowered = 0                                # how often n is not the rounded number
    one_spread = 0                             # how often n = 1
    ties = 0                                   # targets that lie exactly between two whole strikes
    for row in table.itertuples():             # one position at a time
        delta = row.delta0 / row.n_spreads     # the delta of one spread
        wanted = round(TARGET_DELTA * row.capital_at_entry / (100 * delta * row.spot0))
        if max(wanted, 1) != row.n_spreads:
            lowered = lowered + 1
        if row.n_spreads == 1:
            one_spread = one_spread + 1
        for target, strike in [(row.target_short, row.strike_short), (row.target_long, row.strike_long)]:
            other = 2 * target - strike        # the strike that would be equally near on the other side
            nearest = round(other / 0.05) * 0.05                 # the nearest multiple of 0.05 index points
            if abs(other - nearest) < TINY:
                ties = ties + 1

    print("\nAll closed positions of the eight runs:", len(table))
    print("  entry delta %.4f to %.4f | margin %.1f%% to %.1f%% of the capital" % (table["capital_delta0"].min(),
          table["capital_delta0"].max(), 100 * margin.min(), 100 * margin.max()))
    print("  n other than the rounded number:", lowered, "| n = 1:", one_spread, "| possible ties between strikes:", ties)
    print("  entries with a deficit:", deficit.sum(), "| of these with the widest gap:", (deficit & widest).sum())
    print("  sold strike / index: highest at an entry %.3f, highest at an exit %.3f"
          % ((table["strike_short"] / table["spot0"]).max(), (table["strike_short"] / table["spot_exit"]).max()))
    print("  profit exits with a loss:", ((table["reason"] == "profit") & (table["pnl"] < 0)).sum(),
          "| loss exits with a gain:", ((table["reason"] == "loss") & (table["pnl"] > 0)).sum())
    print("  fewest days left at an exit:", table["dte_exit"].min())


def print_strike_comparison():
    """The strategy next to the first runs with S * (1 - sigma * sqrt(tau)), and the entries of March 2020."""

    print("\nThe strike S*exp(-x) (exp) and S*(1-x) (simple), x = sigma * sqrt(tau)")
    for period in RUNS:
        run = RUNS[period]
        for fill in FILLS:
            for version in ["exp", "simple"]:
                days = read_account(version, run, fill)
                result = measures(list(days["date"]), list(days["return"]), list(days["bill"]))
                print("  %s %-4s %-6s growth %.2f%% | Sharpe %.2f | highest crash loss %.1f%%"
                      % (period, fill, version, result["growth"], result["sharpe"], 100 * days["crash"].max()))
    for version in ["exp", "simple"]:
        table = read_positions(version, "cboe_2020-2026", "f025")
        table = table[table["entry_time"].str[:7] == "2020-03"]                # only the entries of March 2020
        distance = 1 - table["strike_short"] / table["spot0"]
        print("  March 2020, f025, %-6s entries %d | sold put on average %.1f%% below the index | spreads on average %.0f"
              % (version, len(table), 100 * distance.mean(), table["n_spreads"].mean()))


# ----------------------------------------------------------------- the data rules

def print_counts():
    """How often every data rule was used, from the counts each run saved, and the waiting exits from its log."""

    print("\nThe data rules (one line for each run)")
    for run in RUNS.values():
        for fill in FILLS:
            row = pd.read_csv(RESULTS + "exp/counts_" + run + "_" + fill + ".csv").iloc[0]     # .iloc[0] = the first (only) row
            waited = 0                         # snapshots outside the trading hours at which an exit was due
            with open(LOCAL_RUNS + "log_exp_" + run + "_" + fill + ".txt", encoding="utf-8") as log:
                for line in log:
                    if "where an exit was due and waited" in line:
                        waited = int(line.split(":")[1])         # the number behind the colon
            print("  %-20s %-4s | checks with a position %d | sold put missing %d, bought put missing %d, valued at 0 %d, prices only %d"
                  % (run, fill, row["checks_with_position"], row["sold_put_missing"], row["bought_put_missing"],
                     row["bought_put_at_zero"], row["valued_at_mid_only"]))
            print("  %25s | broken quote held %d, opening refused %d | index for the forward %d, exits with it %d | credit refused %d, mid refused %d"
                  % ("", row["broken_quote_held"], row["openings_blocked_broken"], row["delta_with_index"], row["exits_with_index"],
                     row["credit_rejected"], row["mid_rejected"]))
            print("  %25s | no 30-day volatility %d, nearest expiry %d | days without prices %d, of these with a position %d | exits that waited %d"
                  % ("", row["openings_blocked_no_vol30"], row["openings_with_replaced_vol30"], row["days_without_prices"],
                     row["of_which_position_held"], waited))


def print_volatility():
    """The volatility of the put nearest to the index, the stress days and the expiry dates, for each data set."""

    for name in VOLATILITY_FILES:
        near_file, daily_file = VOLATILITY_FILES[name]
        near = pd.read_csv(near_file, usecols=["quote_datetime", "root", "expiration", "strike", "spot"])
        distance = (near["strike"] / near["spot"] - 1).abs()     # a fraction of the index
        print("\n%s: %d volatilities | distance of the strike from the index: median %.3f%%, largest %.2f%%"
              % (name, len(near), 100 * distance.median(), 100 * distance.max()))

        daily = pd.read_csv(daily_file)
        known = daily[daily["threshold"].notna()]                # notna: the cell is not empty
        print("  daily 30-day volatilities: %d, from %s to %s | first threshold on %s | the 252nd value on %s"
              % (len(daily), daily["date"].iloc[0], daily["date"].iloc[-1], known["date"].iloc[0], daily["date"].iloc[251]))
        print("  days with a threshold: %d | stress days: %d = %.1f%%"
              % (len(known), known["stress"].sum(), 100 * known["stress"].mean()))

        # the weekday of every SPX expiry date, before and after the change of 1 February 2015
        expiries = near[["root", "expiration"]].drop_duplicates()              # every expiry once
        for root in ["SPX", "SPXQ", "SPXW"]:
            dates = sorted(expiries[expiries["root"] == root]["expiration"])
            if len(dates) == 0:
                continue
            old = {}                           # weekday -> number of dates before February 2015
            new = {}                           # the same from February 2015 on
            saturdays = []                     # the Saturdays from February 2015 on
            for date in dates:
                weekday = pd.Timestamp(date).day_name()          # e.g. "Saturday"
                if date < "2015-02-01":
                    old[weekday] = old.get(weekday, 0) + 1       # .get(weekday, 0): 0 if it is not there yet
                else:
                    new[weekday] = new.get(weekday, 0) + 1
                    if weekday == "Saturday":
                        saturdays.append(date)
            print("  %-4s expiries %d, from %s to %s | before February 2015 %s | later %s | later Saturdays %s"
                  % (root, len(dates), dates[0], dates[-1], old, new, saturdays))


def print_vix():
    """The daily 30-day volatility of each data set against the closing value of the VIX."""

    print("\nThe 30-day volatility against the VIX (both in volatility points)")
    vix = {}                                   # date -> close of the VIX
    table = pd.read_csv(VIX_FILE)
    for written, close in zip(table["DATE"], table["CLOSE"]):
        month, day, year = written.split("/")  # "01/02/2003" -> "01", "02", "2003"
        vix[year + "-" + month + "-" + day] = float(close)
    vix_days = sorted(vix)                     # every trading day, oldest first
    place = {}                                 # date -> its number 0, 1, 2, ...
    for i in range(len(vix_days)):
        place[vix_days[i]] = i

    for name in VOLATILITY_FILES:
        daily = pd.read_csv(VOLATILITY_FILES[name][1])
        ours = []                              # our values
        theirs = []                            # the VIX on the same days
        our_changes = []                       # the change from the trading day before, only if both days have a value
        their_changes = []
        before = None                          # (date, our value) of the row before
        for date, value in zip(daily["date"], daily["vol30"]):
            if date not in vix:                # no VIX on this day
                continue
            points = 100 * value               # a fraction -> volatility points
            ours.append(points)
            theirs.append(vix[date])
            if before is not None and place[date] - place[before[0]] == 1:     # neighbouring trading days
                our_changes.append(points - before[1])
                their_changes.append(vix[date] - vix[before[0]])
            before = (date, points)
        # .corr() is the correlation of two columns
        level = pd.Series(ours).corr(pd.Series(theirs))
        change = pd.Series(our_changes).corr(pd.Series(their_changes))
        print("  %-10s days %d | correlation of the level %.3f, of the daily changes %.2f" % (name, len(ours), level, change))


def print_month_ends():
    """How many positions on cobweb were opened or closed on the last trading day of a month."""

    print("\nCobweb, positions on the last trading day of a month")
    for fill in FILLS:
        days = list(read_account("exp", RUNS["2003-2011"], fill)["date"])
        month_ends = []
        for i in range(len(days)):
            # the last day of the list, or the next day is in another month ([:7] = "2008-10")
            if i == len(days) - 1 or days[i + 1][:7] != days[i][:7]:
                month_ends.append(days[i])
        table = read_positions("exp", RUNS["2003-2011"], fill)
        opened = table["entry_time"].str[:10].isin(month_ends)                 # .isin: True if the date is in the list
        closed = table["exit_time"].str[:10].isin(month_ends)
        print("  %-4s closed positions %d | opened on a month-end %d | closed on a month-end %d"
              % (fill, len(table), opened.sum(), closed.sum()))


# ----------------------------------------------------------------- the work

def compare_with_summary():
    """The growth and the Sharpe ratio of the eight runs must equal those of evaluate_spot.py (its own formulas)."""

    summary = pd.read_csv(RESULTS + "summary.csv")
    largest = 0.0                              # the largest difference
    for period in RUNS:
        for fill in FILLS:
            days = read_account("exp", RUNS[period], fill)
            ours = measures(list(days["date"]), list(days["return"]), list(days["bill"]))
            # the one row of this run in the summary
            row = summary[(summary["period"] == period) & (summary["fill"] == fill) & (summary["version"] == "exp")
                          & (summary["part"] == "all")].iloc[0]
            largest = max(largest, abs(ours["growth"] / 100 - row["growth"]), abs(ours["sharpe"] - row["sharpe"]),
                          abs(ours["fall"] / 100 - row["largest fall"]))
    print("\nLargest difference to results/summary.csv: %.1e" % largest)


def main():
    index = read_index()
    print("THE PERIODS OF THE THESIS")
    print_period("cobweb_2003-2011", "2003-01-01", "2011-12-31", index)
    print_period("cboe_2012-2019", "2012-01-01", "2019-12-31", index)
    print_period("cboe_2020-2026", "2020-01-01", "2026-12-31", index)
    print("\nTHE TWO OLDER DATA SETS ON THE SAME TWO YEARS")
    print_period("cobweb_2003-2011", "2010-01-01", "2011-12-31", index)
    print_period("optionsdx_2010-2012", "2010-01-01", "2011-12-31", index)

    print("\nTHE POSITIONS")
    for run, first, last in [("cobweb_2003-2011", "2003-01-01", "2011-12-31"), ("cboe_2012-2019", "2012-01-01", "2019-12-31"),
                             ("cboe_2020-2026", "2020-01-01", "2026-12-31"), ("cobweb_2003-2011", "2010-01-01", "2011-12-31"),
                             ("optionsdx_2010-2012", "2010-01-01", "2011-12-31"), ("optionsdx_2010-2012", "2010-01-01", "2012-12-31")]:
        for fill in FILLS:
            print_positions(run, fill, first, last)
    print_ranges()
    print_strike_comparison()
    print_counts()
    print_volatility()
    print_vix()
    print_month_ends()
    compare_with_summary()


if __name__ == "__main__":                     # only when this file is started directly
    main()
