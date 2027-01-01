"""
FIGURES AND EXCEL FILES OF THE ALPRIME STRATEGY (24 December 2026)

What this file is for:
    Since 24 December 2026 the version with spot (strike S * exp(-sigma * sqrt(tau)), folder results/exp) is THE Alprime Strategy.
    This file draws its usual six figures and writes its three Excel files, in the same form as always:
      1 return, 2 volatility, 3 Sharpe ratio, 4 delta, 5 crash loss, 6 crash curve

      Alprime_Strategy.xlsx             2012-2019 and 2020-2026   Cboe, a check every 15 minutes
      Alprime_Strategy_2010-2012.xlsx                             optionsdx, a check every 30 minutes
      Alprime_Strategy_2003-2011.xlsx                             cobweb, one check a day

    Everything is drawn and written by the functions of Backtests/shared (alprime_report.py, crash_curves.py), so the look is
    the same. They are only imported, not changed. "crash" puts the new crash curves into the comparison of all strategies.

    The older version (strike from the forward) is in ../version_with_forward.

Data licence: it reads daily account values and, from the local folder of this computer, the position at the end of every day. It writes
    only summaries.

HOW TO RUN IT (from the main folder, a few minutes)
    python -B Backtests/Alprime_Strategy/work/spot/report_spot.py figures
    python -B Backtests/Alprime_Strategy/work/spot/report_spot.py crash
"""

import os
import sys

import openpyxl                                # opens a finished Excel file, to change a text
import pandas as pd

WORDS = sys.argv[1:]                           # what was typed. Remember it now: the programs below read sys.argv too
if __name__ == "__main__":                     # files_for_ivo_figures.py imports this file and keeps its own words
    sys.argv = [sys.argv[0]]

sys.path.insert(0, "Backtests/shared")         # so that Python finds the two programs below
import alprime_report as report                # our formulas, figures and the Excel function
import crash_curves as crash                   # figure 6 and the comparison of all strategies


# ----------------------------------------------------------------- settings

RESULTS = "Backtests/Alprime_Strategy/work/spot/results/exp/"                  # daily account values
SUMMARY = "Backtests/Alprime_Strategy/work/spot/results/summary.csv"           # the numbers of evaluate_spot.py, to compare
LOCAL = "C:/Dokumente/Masterarbeit_local/"
POSITIONS = LOCAL + "spot/runs/positions_exp_"                   # the position at the end of every day, this computer only
OPTIONSDX_PUTS = LOCAL + "test_2003-2011/alprime/optionsdx/puts/spx_"          # only for the index at the last check
FOLDER = "Backtests/Alprime_Strategy/"
INDEX_FILES = ["Data/09_total_return/SP500TR_daily_2002-2012.csv", "Data/09_total_return/SP500TR_daily.csv"]
CURVE_NAMES = ["mean", "median", "low5", "high95", "worst"]      # the lines of figure 6
SMALL = 1e-6                                   # how far a number may be from another calculation of it

# for each period: the name of the run, the folder of the figures, and the words about the checks
PERIODS = {
    "2003-2011": {"run": "cobweb_2003-2011", "folder": "once_a_day",
                  "checks": "one check a day (cobweb data)", "excel_note": "One check a day, cobweb data."},
    "2010-2012": {"run": "optionsdx_2010-2012", "folder": "maximum_checks",
                  "checks": "a check every 30 minutes from 10:00 to 15:30 (optionsdx data)",
                  "excel_note": "A check every 30 minutes, optionsdx data."},
    "2012-2019": {"run": "cboe_2012-2019", "folder": "maximum_checks", "checks": "opening and closing only from 10:00 to 15:45",
                  "excel_note": ""},
    "2020-2026": {"run": "cboe_2020-2026", "folder": "maximum_checks", "checks": "opening and closing only from 10:00 to 15:45",
                  "excel_note": ""},
}
# the Excel files: name -> its periods
EXCEL = {"Alprime_Strategy_2003-2011.xlsx": ["2003-2011"], "Alprime_Strategy_2010-2012.xlsx": ["2010-2012"],
         "Alprime_Strategy.xlsx": ["2012-2019", "2020-2026"]}


def require(ok, reason):
    """Stop with an error if something is not as it must be."""
    if not ok:
        raise RuntimeError(reason)


# ----------------------------------------------------------------- step 1: read one run

def index_at_last_check(period, equity):
    """
    The index at the last check of every day, for the crash curve. At 16:15 (cobweb, Cboe) it is the official close. optionsdx
    ends at 15:30 (12:30), so the index is read from its prices; on a day without prices the last value stays.
    """

    if period != "2010-2012":
        return list(equity["index_close"])
    last = {}                                  # date -> index at the last check of the day
    for month in sorted(equity["date"].str[:7].unique()):        # "2010-01", "2010-02", ...
        table = pd.read_csv(OPTIONSDX_PUTS + month + ".csv", usecols=["quote_datetime", "spot"]).drop_duplicates("quote_datetime")
        for when, spot in zip(table["quote_datetime"], table["spot"]):         # in the order of time
            last[when[:10]] = spot             # overwritten until the last check of the day
    result = []
    value = None
    for day in equity["date"]:
        value = last.get(day, value)           # .get: the value before if the day has no prices
        result.append(value)
    return result


def read_run(period, fill):
    """The daily numbers of one run in the form that alprime_report.py wants, and the position at the end of every day."""

    name = PERIODS[period]["run"] + "_" + fill + ".csv"
    equity = pd.read_csv(RESULTS + "equity_" + name)
    positions = pd.read_csv(POSITIONS + name).set_index("date")                # rows are found by their date
    run = {"days": list(equity["date"]), "returns": [], "bills": [], "values": [], "delta": list(equity["portfolio_delta"]),
           "crash": [], "spot": index_at_last_check(period, equity), "held": []}
    before = report.START_VALUE
    for row in equity.itertuples():            # one day at a time
        value = report.START_VALUE + row.total_pnl               # dollars
        run["values"].append(value)
        run["returns"].append(value / before - 1.0)
        run["bills"].append(row.interest_today / row.interest_base)
        # margin + open profit = the most the position can still lose, dollars
        run["crash"].append((row.margin + row.unrealised) / value)
        held = None                            # (sold strike, bought strike, number of spreads, price of one spread)
        if row.date in positions.index:
            one = positions.loc[row.date]      # .loc = by label, here the date
            held = (one["strike_short"], one["strike_long"], one["n_spreads"], one["mark"] / one["n_spreads"])
        run["held"].append(held)
        before = value
    # the most the position can lose, worked out from its strikes, must be the crash loss of the account
    for i in range(len(run["days"])):
        loss = 0.0
        if run["held"][i] is not None:
            sold, bought, number, price = run["held"][i]
            loss = 100.0 * number * (sold - bought - price) / run["values"][i]
        require(abs(loss - run["crash"][i]) < SMALL, "another crash loss on " + run["days"][i])
    add_measures(run)
    return run


# ----------------------------------------------------------------- step 2: compute

def read_index(days, bills):
    """The S&P 500 with dividends on the same days, from $10M (as read_index of alprime_report.py, but from both files)."""

    closes = {}                                # date -> close with dividends
    for path in INDEX_FILES:
        for row in report.read_rows(path):
            if row["Date"] not in closes:      # both files have December 2011 and January 2012
                closes[row["Date"]] = float(row["tr_close"])
    all_days = sorted(closes)
    before = closes[all_days[all_days.index(days[0]) - 1]]       # the close before the first day
    index = {"days": days, "returns": [], "bills": bills, "values": []}
    value = report.START_VALUE
    for day in days:
        day_return = closes[day] / before - 1.0
        value = value * (1.0 + day_return)
        index["returns"].append(day_return)
        index["values"].append(value)
        before = closes[day]
    return index


def add_measures(run):
    """Everything the figures need, with the formulas of alprime_report.py."""

    index = read_index(run["days"], run["bills"])
    for kind, ranges in [("30", report.block_ranges(run["days"])), ("year", report.year_ranges(run["days"]))]:
        mine = report.period_measures(run, ranges)               # (returns, Sharpe ratios)
        theirs = report.period_measures(index, ranges)
        run["return_" + kind] = {"strategy": mine[0], "index": theirs[0]}
        run["sharpe_" + kind] = {"strategy": mine[1], "index": theirs[1]}
        named = []                             # the first and the last day of every block or year
        for first, last in ranges:
            named.append((run["days"][first], run["days"][last]))
        run["blocks" if kind == "30" else "years"] = named
    for window in [30, 365]:                   # calendar days
        run["vol_%d" % window] = report.rolling_volatility(run, window)
        run["vol_index_%d" % window] = report.rolling_volatility(index, window)
    run["whole"] = report.whole_period(run)
    run["whole_index"] = report.whole_period(index)


def crash_curve(run):
    """
    The lines of figure 6: the change of the account in % if the index suddenly falls by 0, 1, ..., 100% and stays there
    until expiry. First for every day, then the mean, the median, the 5% and 95% points and the worst day for each fall.
    """

    curve = {}
    for name in CURVE_NAMES:
        curve[name] = []
    for fall in range(0, 101):                 # 0, 1, ..., 100
        numbers = []                           # the change of the account on every day
        for i in range(len(run["days"])):
            change = 0.0                       # a day without a position changes nothing
            if run["held"][i] is not None:
                sold, bought, number, price = run["held"][i]
                index = run["spot"][i] * (1.0 - fall / 100.0)                  # the index after the fall
                worth = max(sold - index, 0.0) - max(bought - index, 0.0)      # one spread at expiry, index points
                change = -100.0 * number * (worth - price) / run["values"][i]  # a share of the account value
            numbers.append(100.0 * change)     # in %
        numbers.sort()                         # the largest loss first
        count = len(numbers)
        curve["mean"].append(sum(numbers) / count)
        curve["median"].append(report.median(numbers))
        curve["low5"].append(numbers[int(0.05 * (count - 1))])
        curve["high95"].append(numbers[int(0.95 * (count - 1))])
        curve["worst"].append(numbers[0])
    return curve


def check(period, fill, run):
    """The main numbers must be those of evaluate_spot.py, which works them out with its own formulas."""

    table = pd.read_csv(SUMMARY)
    row = table[(table["period"] == period) & (table["fill"] == fill) & (table["version"] == "exp") & (table["part"] == "all")]
    require(len(row) == 1, "not one line in the summary")
    row = row.iloc[0]                          # .iloc[0] = the first (and only) row
    for name, ours in [("growth", run["whole"]["growth"]), ("volatility", run["whole"]["volatility"]), ("sharpe", run["whole"]["sharpe"]),
                       ("largest fall", run["whole"]["fall"]), ("highest crash loss", max(run["crash"]))]:
        require(abs(ours - row[name]) < SMALL, period + " " + fill + ": another " + name)


# ----------------------------------------------------------------- step 3: draw and write

def look_of(period):
    """The names and notes under the figures of one period."""

    look = dict(report.LOOK)                   # a copy of the usual texts, two of them changed
    look["note"] = ("Alprime Strategy: 60-day stress rule, entry delta 0.3, exits 0.20 / 0.40, " + PERIODS[period]["checks"]
                    + ",\nP&L reinvested from $10M, ")
    if period in ["2003-2011", "2010-2012"]:
        look["delta_note"] = "Lines: entry 0.3, exits 0.20 and 0.40. On days without a delta: the last one."
    return look


def make_report():
    """All figures and Excel files."""

    for file in EXCEL:
        report.PERIODS = EXCEL[file]           # the Excel function goes through this list
        runs = {}                              # (period, fill) -> every number of its figures. One file = the same axes
        for period in EXCEL[file]:
            for fill in report.FILLS:          # "mid" and "f025"
                runs[(period, fill)] = read_run(period, fill)
                check(period, fill, runs[(period, fill)])
        for period, fill in runs:
            folder = FOLDER + "figures/" + PERIODS[period]["folder"] + "/" + fill + "/" + period + "/"
            report.draw_run(runs, period, fill, folder, look_of(period))       # figures 1 to 5
            crash.draw_figure("Alprime Strategy", crash_curve(runs[(period, fill)]), period, fill, folder + "6_crash_curve.png")
            print("figures written:", folder)
        report.write_excel(runs, FOLDER + file)
        if len(EXCEL[file]) == 1:              # the usual texts of the Excel file speak of 2026
            change_texts(FOLDER + file, EXCEL[file][0])


def change_texts(file_name, period):
    """The first lines of the sheets for the two older periods."""

    note = PERIODS[period]["excel_note"]
    book = openpyxl.load_workbook(file_name)
    book["Summary"]["A1"] = ("Alprime Strategy, " + period + ", P&L reinvested from $10M. Growth: compounded, a year = 252 trading days. " + note)
    book["Return years"]["A1"] = "Return of each calendar year (figure 1, bottom). " + note
    book["Sharpe years"]["A1"] = "Sharpe ratio of each calendar year (figure 3, bottom). " + note
    for name in ["Return 30 days", "Sharpe 30 days", "Volatility", "Delta", "Crash loss"]:
        book[name]["A1"] = book[name]["A1"].value + " " + note
    book.save(file_name)


def update_crash_comparison():
    """The new crash curves of 2012-2019 and 2020-2026 into the table, the charts and the Excel file of all strategies."""

    table = pd.read_csv(crash.CURVES, float_precision="round_trip")        # exact decimals, so the others stay as they are
    others = table[table["strategy"] != "Alprime Strategy"]
    rows = []
    for period in ["2012-2019", "2020-2026"]:
        for fill in report.FILLS:
            run = read_run(period, fill)
            curve = crash_curve(run)
            for fall in range(0, 101):
                row = {"strategy": "Alprime Strategy", "period": period, "fill": fill, "fall": fall}
                for name in CURVE_NAMES:
                    row[name] = curve[name][fall]
                row["days"] = len(run["days"])
                rows.append(row)
    new = pd.DataFrame(rows)
    require(list(new.columns) == list(table.columns), "other columns in the table: " + str(list(table.columns)))
    require(len(new) == (table["strategy"] == "Alprime Strategy").sum(), "another number of lines")
    pd.concat([new, others]).to_csv(crash.CURVES, index=False)                 # the Alprime Strategy stays the first one
    curves = crash.read_curves()
    report.PERIODS = ["2012-2019", "2020-2026"]
    for period in report.PERIODS:
        for fill in report.FILLS:
            crash.draw_comparison(curves, period, fill)
    crash.write_excel(curves)
    print("comparison of the crash curves written:", len(curves), "curves")


# ----------------------------------------------------------------- what was typed

if __name__ == "__main__":
    if WORDS == ["figures"]:
        make_report()
    elif WORDS == ["crash"]:
        update_crash_comparison()
    else:
        print("unknown words:", WORDS)
