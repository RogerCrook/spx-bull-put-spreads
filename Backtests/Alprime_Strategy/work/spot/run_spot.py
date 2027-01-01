"""
RUN THE ALPRIME STRATEGY WITH SPOT (24 December 2026)

What this file is for:
    It starts backtest_spot.py with the parameters below. One set of rules for all
    periods: the version of 16 December, the newest data rules (21 December), and sigma from the put nearest to
    the index (make_volatility.py). Two versions of the target of the sold put:
        exp      S * exp(-sigma * sqrt(tau))     the version for the thesis
        simple   S * (1 - sigma * sqrt(tau))     linear approximation, for comparison

    $10M at the start of every period, profits and losses reinvested, stress rule on, mid and f = 0.25:
        cobweb     2003-2011   one check a day
        optionsdx  2010-2012   a check every 30 minutes, 10:00 to 15:30
        cboe       2012-2019   a check every 15 minutes, trades from 10:00 to 15:45 (12:45)
        cboe       2020-2026   the same

    "old" runs the same program with the old rules. It must give the old results to the cent.
    "again" runs a version once more and compares it with its saved values (after a change of the program).

Data licence: prices, trades and positions stay in C:/Dokumente/Masterarbeit_local/spot/runs. Only the daily account
    values and the counts are copied into results/exp and results/simple of this folder.

HOW TO RUN IT (from the main folder)
    python -B Backtests/Alprime_Strategy/work/spot/run_spot.py calendar
        (once: the calendar of the Cboe data)
    python -B Backtests/Alprime_Strategy/work/spot/run_spot.py old cobweb 2003-2011 f025
    python -B Backtests/Alprime_Strategy/work/spot/run_spot.py old cboe 2012 mid
    python -B Backtests/Alprime_Strategy/work/spot/run_spot.py trial exp cboe 2015-08,2015-09 f025
    python -B Backtests/Alprime_Strategy/work/spot/run_spot.py run exp cobweb 2003-2011 mid
    python -B Backtests/Alprime_Strategy/work/spot/run_spot.py again simple cobweb 2003-2011 mid
"""

import contextlib                              # sends printed text into a file
import os
import shutil                                  # copies files
import sys

import pandas as pd

WORDS = sys.argv[1:]
WORK_FOLDER = "Backtests/Alprime_Strategy/work/"
sys.path.insert(0, "Code")                     # shared rate and delta functions
sys.path.insert(0, WORK_FOLDER + "spot")       # backtest_spot.py

import backtest_spot as backtest               # the backtest with spot
import s03_rates as rates                      # the T-bill rates (the backtest uses the same module)


# ----------------------------------------------------------------- settings

LOCAL = "C:/Dokumente/Masterarbeit_local/"     # outside the project
SPOT = LOCAL + "spot/"                         # the files of this study
OLD_DATA = LOCAL + "test_2003-2011/alprime/"   # the prepared puts, rates and calendars of cobweb and optionsdx
RESULTS = WORK_FOLDER + "spot/results/"        # inside the project: daily account values and counts
STRIKES = {"exp": "exp_spot", "simple": "simple_spot"}           # the version -> the switch of the backtest

# For each source: the puts, the puts without a forward, the calendar, the rates (None = the usual folder), and the
# old and new files of the at-the-money volatility and the daily 30-day volatility
SOURCES = {
    "cboe": {"puts": "Data/04_greeks", "index_puts": SPOT + "index_puts", "sessions": SPOT + "sessions_cboe.csv",
             "rates": None,
             "old": ["Data/05_atm_vol.csv", "Data/06_vol30.csv"],
             "new": ["Data/13_atm_vol_spot.csv", "Data/14_vol30_spot.csv"]},
    "cobweb": {"puts": OLD_DATA + "cobweb/puts", "index_puts": None, "sessions": OLD_DATA + "cobweb/sessions.csv",
               "rates": OLD_DATA + "cobweb/rates",
               "old": ["Data/12_cobweb/atm_vol.csv", "Data/12_cobweb/vol30.csv"],
               "new": ["Data/12_cobweb/atm_vol_spot.csv", "Data/12_cobweb/vol30_spot.csv"]},
    "optionsdx": {"puts": OLD_DATA + "optionsdx/puts", "index_puts": None, "sessions": OLD_DATA + "optionsdx/sessions.csv",
                  "rates": OLD_DATA + "optionsdx/rates",
                  "old": ["Data/11_optionsdx/atm_vol.csv", "Data/11_optionsdx/vol30.csv"],
                  "new": ["Data/11_optionsdx/atm_vol_spot.csv", "Data/11_optionsdx/vol30_spot.csv"]},
}

# The newest data rules (21 December), the same switches as NEW_RULES of ../test_2003-2011/run_old_data.py
# These are the settings of the two Alprime runs. Keep them here so the
# researcher does not need the earlier backtests to select the parameters.
def base_settings(fill):
    if fill not in ("mid", "f025"):
        raise ValueError("Choose mid or f025")
    return {
        "SIZING": "capital", "CAPITAL": 10_000_000, "CAPITAL_MODE": "reinvest",
        "TARGET_DELTA": 0.30, "EXIT_MODE": "capital_fixed",
        "EXIT_PROFIT_AT": 0.20, "EXIT_LOSS_AT": 0.40,
        "DEFICIT_UNIT": "dollars", "RECOVERY_MODE": "latest",
        "RECOVERY_LEVER": "long_strike", "RECOVERY_TARGET": "credit_plus_deficit",
        "STRIKE_MODE": "sd",                   # overwritten below except in the earlier runs
        "LONG_STRIKE_MODE": "share_of_index", "LONG_GAP_SHARE": 0.0676,
        "LONG_GAP_STEP_SHARE": 0.0025, "LONG_GAP_MAX_SHARE": 0.135,
        "QUOTE_LOOKBACK": "two", "LONG_LEG_MISSING": "worthless_if_cheap",
        "LONG_LEG_ZERO_MAX_MID": 0.10, "SAFETY_NET": True,
        "STRESS_MIN_DAYS": 60, "TRADE_FROM": "10:00:00",
        "EXECUTION": "mid" if fill == "mid" else "share",
        "FILL_SHARE": 0.5 if fill == "mid" else 0.25,  # ignored at the midpoint
    }


NEWEST_RULES = {
    "VOL30_MAX_GAP": 21,                       # no expiry on one side of 30 days: the nearest one, at most 21 days away
    "MID_WITHOUT_DELTA": True,                 # prices but no delta: valued at mid, nothing traded
    "SETTLE_AT_EXPIRY": True,                  # still open on the last trading day: settled at the index close
    "READ_DELTA_SOURCE": True,                 # no forward: the index stands in, only for a position we hold
    "REVIEW_RULES": True,                      # limits for the credit, only unbroken last prices
}


# ----------------------------------------------------------------- the calendar of the Cboe data

def write_calendar():
    """
    One row for every trading day of the Cboe data: date, index_close, last_check, checks (as for the old data).
    checks = the number of snapshots in the data, 27 on a normal day.
    """

    times = pd.read_csv("Data/05_atm_vol.csv", usecols=["quote_datetime"])["quote_datetime"].drop_duplicates()
    closes = pd.read_csv("Data/07_index_close/GSPC_daily.csv", usecols=["Date", "Close"])
    close_of = dict(zip(closes["Date"].str[:10], closes["Close"]))             # date -> official close
    rows = []
    # groupby with the date (the first 10 characters): one small list of snapshots for each day
    for date, one_day in times.groupby(times.str[:10]):
        rows.append({"date": date, "index_close": close_of[date], "last_check": one_day.max()[11:], "checks": len(one_day)})
    table = pd.DataFrame(rows)
    os.makedirs(SPOT, exist_ok=True)
    table.to_csv(SOURCES["cboe"]["sessions"], index=False)
    print("days", len(table), "| last check", table["last_check"].value_counts().to_dict(),
          "| snapshots a day", table["checks"].value_counts().to_dict())


# ----------------------------------------------------------------- one run

def months_of(period):
    """
    The months of a period: "2003-2011" = January 2003 to December 2011, "2012" = one year,
    "2015-08,2015-09" = exactly these months. The Cboe data ends in August 2026.
    """

    if "," in period:
        return period.split(",")               # a list of the parts between the commas
    first = int(period[:4])
    last = int(period[-4:])
    months = []
    for year in range(first, last + 1):        # range stops one before its end
        for number in range(1, 13):
            month = "%d-%02d" % (year, number)
            if month <= "2026-08":             # text like "2026-08" sorts in the order of time
                months.append(month)
    return months


def start(source, period, fill, which):
    """
    One run. fill: "mid" or "f025". which: "exp" or "simple" (the rules with spot) or "old" (the rules before).
    """

    files = SOURCES[source]
    months = months_of(period)
    settings = base_settings(fill)            # the version of 16 December, a copy
    settings["TEST_MONTHS"] = months
    settings["GREEKS_FOLDER"] = files["puts"]
    volatility_files = files["old"] if which == "old" else files["new"]
    settings["ATM_FILE"] = volatility_files[0]
    settings["VOL30_FILE"] = volatility_files[1]
    if source != "cboe":
        settings["TRADE_FROM"] = None          # the prepared prices only have checks at which we may trade
    if which != "old" or source != "cboe":     # the old runs of cobweb and optionsdx had the newest data rules, too
        settings.update(NEWEST_RULES)
        settings["SESSIONS_FILE"] = files["sessions"]
        settings["INDEX_PUTS_FOLDER"] = files["index_puts"]
    if which != "old":
        settings["STRIKE_MODE"] = STRIKES[which]
    if files["rates"] is not None:
        rates.FOLDER = files["rates"]          # with the rates before December 2011

    name = which + "_" + source + "_" + period.replace(",", "_") + "_" + fill
    folder = SPOT + "runs/"
    os.makedirs(folder, exist_ok=True)         # exist_ok=True: no error if it is there already
    for kind in ["trades", "equity", "quarters", "quotes", "missing", "positions", "counts"]:
        settings[kind.upper() + "_FILE"] = folder + kind + "_" + name + ".csv"     # e.g. TRADES_FILE
    for setting in settings:
        if not hasattr(backtest, setting):     # a typing mistake would otherwise change nothing
            raise RuntimeError("unknown setting " + setting)
        setattr(backtest, setting, settings[setting])            # the same as backtest.TRADE_FROM = ...

    # the printout holds every trade: into the log file, not onto the screen
    with open(folder + "log_" + name + ".txt", "w", encoding="utf-8") as log:
        with contextlib.redirect_stdout(log):
            backtest.main()
    print("finished", name, flush=True)
    return settings, name


def compare_with_old(settings, source, period, fill):
    """The old rules must give the old daily values. Prints the largest difference in dollars."""

    if source == "cobweb":
        file = WORK_FOLDER + "test_2003-2011/results/equity_cobweb_2003-2011_" + fill + ".csv"
    elif source == "optionsdx":
        file = "Backtests/Comparison/optionsdx_2010-2012/results/equity_optionsdx_2010-2012_" + fill + ".csv"
    elif period < "2020":
        file = WORK_FOLDER + "results/alprime/equity_alprime_2012-2019_" + fill + ".csv"
    else:
        file = WORK_FOLDER + "results/alprime/equity_alprime_2020-2026_" + fill + ".csv"
    old = pd.read_csv(file)
    new = pd.read_csv(settings["EQUITY_FILE"])
    old = old.iloc[:len(new)]                  # .iloc = by position: as many first rows as the new run has
    if list(old["date"]) != list(new["date"]):
        raise RuntimeError("other days than in the old run")
    gap = (old["total_pnl"] - new["total_pnl"]).abs().max()
    print("   days", len(new), "| largest difference to the old run:", round(gap, 6), "dollars")


# ----------------------------------------------------------------- what was typed

if __name__ == "__main__":                     # only when this file is started directly
    if WORDS[0] == "calendar":
        write_calendar()
    elif WORDS[0] == "old":
        run_settings, run_name = start(WORDS[1], WORDS[2], WORDS[3], "old")
        compare_with_old(run_settings, WORDS[1], WORDS[2], WORDS[3])
    elif WORDS[0] == "trial":
        start(WORDS[2], WORDS[3], WORDS[4], WORDS[1])
    elif WORDS[0] in ["run", "again"]:
        version, one_source, one_period, one_fill = WORDS[1:5]
        run_settings, run_name = start(one_source, one_period, one_fill, version)
        saved = RESULTS + version + "/"
        ending = "_" + one_source + "_" + one_period + "_" + one_fill + ".csv"
        if WORDS[0] == "again":                # compare only, write nothing into the project
            before = pd.read_csv(saved + "equity" + ending)["total_pnl"]
            now = pd.read_csv(run_settings["EQUITY_FILE"])["total_pnl"]
            print("   largest difference to the saved run:", round((before - now).abs().max(), 6), "dollars, days", len(now))
        else:
            os.makedirs(saved, exist_ok=True)
            for kind in ["equity", "counts"]:  # only account values and counts go into the project
                shutil.copyfile(run_settings[kind.upper() + "_FILE"], saved + kind + ending)
    else:
        print("unknown word:", WORDS[0])
