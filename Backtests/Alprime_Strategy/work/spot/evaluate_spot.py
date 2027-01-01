"""
EVALUATE THE RUNS WITH SPOT (24 December 2026)

What this file is for:
    It measures the eight runs of run_spot.py with the strike S * exp(-sigma * sqrt(tau)) (version "exp", for the thesis),
    and next to them the same runs with S * (1 - sigma * sqrt(tau)) ("simple") and the runs with the forward made before.
    It also counts how often the special cases of the rules happened.

      growth a year = (value at the end / $10M) ** (252 / trading days) - 1
      volatility    = sample standard deviation of the daily returns * sqrt(252)
      Sharpe ratio  = (average daily return - average T-bill return) * 252 / volatility
      largest fall  = the largest drop from the highest value so far, the $10M at the start included
      crash loss    = what the position can still lose, as a share of the value of the account

    The formulas are those of Backtests/shared/alprime_report.py.

Data licence: it prints and saves only sums, averages and counts.

HOW TO RUN IT (from the main folder)
    python -B Backtests/Alprime_Strategy/work/spot/evaluate_spot.py
"""

import os

import numpy as np
import pandas as pd


# ----------------------------------------------------------------- settings

WORK_FOLDER = "Backtests/Alprime_Strategy/work/"
RESULTS = WORK_FOLDER + "spot/results/"
NEW_TRADES = "C:/Dokumente/Masterarbeit_local/spot/runs/trades_"                       # this computer only
OLD_TRADES = "C:/Dokumente/Masterarbeit_local/test_2003-2011/alprime/runs/trades_"     # this computer only

# period -> (name of the new run, daily values of the old run, trades of the old run)
PERIODS = {
    "2003-2011": ("cobweb_2003-2011", WORK_FOLDER + "test_2003-2011/results/equity_cobweb_2003-2011", OLD_TRADES + "cobweb_2003-2011"),
    "2010-2012": ("optionsdx_2010-2012", "Backtests/Comparison/optionsdx_2010-2012/results/equity_optionsdx_2010-2012",
                  OLD_TRADES + "optionsdx_2010-2012"),
    "2012-2019": ("cboe_2012-2019", WORK_FOLDER + "results/alprime/equity_alprime_2012-2019",
                  WORK_FOLDER + "results/alprime/trades_alprime_2012-2019"),
    "2020-2026": ("cboe_2020-2026", WORK_FOLDER + "results/alprime/equity_alprime_2020-2026",
                  WORK_FOLDER + "results/alprime/trades_alprime_2020-2026"),
}
FILLS = ["mid", "f025"]
START = 10_000_000.0                           # dollars
YEAR = 252                                     # trading days of a year
INDEX_FILES = ["Data/09_total_return/SP500TR_daily_2002-2012.csv", "Data/09_total_return/SP500TR_daily.csv"]


# ----------------------------------------------------------------- the measures

def measure(returns, bills, values):
    """Growth, volatility, Sharpe ratio and largest fall of one list of days. values: the account at the end of each day."""

    volatility = returns.std(ddof=1) * YEAR ** 0.5               # ddof=1: divide by N - 1
    sharpe = (returns.mean() - bills.mean()) * YEAR / volatility
    growth = np.prod(1 + returns) ** (YEAR / len(returns)) - 1   # np.prod = the product of all numbers
    high = np.maximum.accumulate(np.concatenate([[values[0] / (1 + returns[0])], values]))         # the highest value so far
    fall = (np.concatenate([[high[0]], values]) / high - 1).min()
    return {"growth": growth, "volatility": volatility, "sharpe": sharpe, "largest fall": fall}


def read_account(file):
    """The daily table of one run: date, value, return, T-bill return, crash loss."""

    table = pd.read_csv(file)
    values = START + table["total_pnl"].values
    before = np.concatenate([[START], values[:-1]])              # the value of the day before
    bills = table["interest_today"].values / table["interest_base"].values
    crash = (table["margin"].values + table["unrealised"].values) / values
    return pd.DataFrame({"date": table["date"], "value": values, "return": values / before - 1, "bill": bills, "crash": crash})


def read_index():
    """The S&P 500 with dividends: date -> daily return."""

    table = pd.concat([pd.read_csv(file) for file in INDEX_FILES])
    table["date"] = table["Date"].str[:10]
    table = table.drop_duplicates("date", keep="last").sort_values("date")     # 2012 is in both files
    return pd.Series(table["tr_close"].pct_change().values, index=table["date"].values)


def all_measures():
    """Every period and fill, new and old, the whole time and every calendar year. Answer: one table."""

    index = read_index()
    rows = []
    for period in PERIODS:
        name, old_values, _ = PERIODS[period]
        for fill in FILLS:
            files = [("exp", RESULTS + "exp/equity_" + name + "_" + fill + ".csv"),
                     ("simple", RESULTS + "simple/equity_" + name + "_" + fill + ".csv"),
                     ("forward", old_values + "_" + fill + ".csv")]
            for which, file in files:
                if not os.path.exists(file):   # this run is not finished yet
                    continue
                account = read_account(file)
                years = account["date"].str[:4]
                for part in ["all"] + sorted(years.unique()):
                    chosen = account if part == "all" else account[years == part]
                    row = {"period": period, "fill": fill, "version": which, "part": part, "days": len(chosen)}
                    row.update(measure(chosen["return"].values, chosen["bill"].values, chosen["value"].values))
                    row["average crash loss"] = chosen["crash"].mean()
                    row["highest crash loss"] = chosen["crash"].max()
                    rows.append(row)
                    if fill == "mid" and which == "exp":        # the index once for each period
                        moves = index.reindex(chosen["date"]).values           # the same days
                        row = {"period": period, "fill": "", "version": "S&P 500", "part": part, "days": len(chosen)}
                        row.update(measure(moves, chosen["bill"].values, np.cumprod(1 + moves)))
                        rows.append(row)
    return pd.DataFrame(rows)


# ----------------------------------------------------------------- the special cases

def count_cases(version):
    """For every run of one version ("exp" or "simple"): the cycles, the exits and how often the special cases happened. Only counts and ranges."""

    rows = []
    for period in PERIODS:
        name, _, old_trades = PERIODS[period]
        for fill in FILLS:
            file = NEW_TRADES + version + "_" + name + "_" + fill + ".csv"
            if not os.path.exists(file):
                continue
            t = pd.read_csv(file)              # one row for each closed position
            # The comparison with the former strike rule is optional.
            old_file = old_trades + "_" + fill + ".csv"
            old = None
            if os.path.isfile(old_file):
                old = pd.read_csv(old_file, usecols=["strike_short", "spot0"])
            width = t["strike_short"] - t["strike_long"]
            credit = t["credit"] / t["n_spreads"]
            margin = t["margin"] / t["capital_at_entry"]
            deficit = t["deficit_at_entry"] > 0
            reasons = t["reason"].value_counts()                 # how often each reason appears
            counts = pd.read_csv(RESULTS + version + "/counts_" + name + "_" + fill + ".csv").iloc[0]         # .iloc[0] = its only row
            days = pd.read_csv(RESULTS + version + "/equity_" + name + "_" + fill + ".csv", usecols=["value_missing"])
            rows.append({
                "version": version, "period": period, "fill": fill, "cycles": len(t), "cycles forward": len(old) if old is not None else np.nan,
                "profit": reasons.get("profit", 0), "loss": reasons.get("loss", 0), "time": reasons.get("gamma", 0),
                "settled": reasons.get("settled", 0),
                "profit exits with a loss": int(((t["reason"] == "profit") & (t["pnl"] < 0)).sum()),
                "loss exits with a gain": int(((t["reason"] == "loss") & (t["pnl"] >= 0)).sum()),
                "entries in stress": int((t["stress"] == True).sum()),
                "entries with a deficit": int(deficit.sum()),
                "widest gap": int((deficit & (t["gap_used"].round(6) == 0.135)).sum()),
                "entry delta from": t["capital_delta0"].min(), "entry delta to": t["capital_delta0"].max(),
                "margin from": margin.min(), "margin to": margin.max(),
                "bad credit": int(((credit <= 0) | (credit >= width)).sum()),
                "highest sold strike / S at entry": (t["strike_short"] / t["spot0"]).max(),
                "highest sold strike / S at exit": (t["strike_short"] / t["spot_exit"]).max(),
                "distance of the sold strike": (1 - t["strike_short"] / t["spot0"]).mean(),
                "distance forward": (1 - old["strike_short"] / old["spot0"]).mean() if old is not None else np.nan,
                "average spreads": t["n_spreads"].mean(),
                "cost of the spread, million $": t["spread_cost"].sum() * 100 / 1e6,
                "fewest days left at an exit": t["dte_exit"].min(),
                "days without a value at the last check": int(days["value_missing"].sum()),
                "sold put missing": counts["sold_put_missing"], "bought put missing": counts["bought_put_missing"],
                "bought put at 0": counts["bought_put_at_zero"], "valued at mid only": counts["valued_at_mid_only"],
                "broken quote held": counts["broken_quote_held"], "opening refused, broken": counts["openings_blocked_broken"],
                "checks with the index": counts["delta_with_index"], "exits with the index": counts["exits_with_index"],
                "credit refused": counts["credit_rejected"], "no 30-day volatility": counts["openings_blocked_no_vol30"],
                "nearest expiry for 30 days": counts["openings_with_replaced_vol30"],
                "days without prices": counts["days_without_prices"]})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------- the work

def main():
    pd.set_option("display.width", 250)        # wide tables stay on one line
    table = all_measures()
    table.to_csv(RESULTS + "summary.csv", index=False)
    whole = table[table["part"] == "all"].copy()
    for name in ["growth", "volatility", "largest fall", "average crash loss", "highest crash loss"]:
        whole[name] = 100 * whole[name]        # fractions -> percent
    print(whole.drop(columns=["part"]).round(2).to_string(index=False))

    print("\nGrowth at f = 0.25 in every year: exp / simple / forward / S&P 500")
    for period in PERIODS:
        one = table[(table["period"] == period) & (table["part"] != "all")]
        spot = one[(one["version"] == "exp") & (one["fill"] == "f025")].set_index("part")
        simple = one[(one["version"] == "simple") & (one["fill"] == "f025")].set_index("part")
        forward = one[(one["version"] == "forward") & (one["fill"] == "f025")].set_index("part")
        index = one[one["version"] == "S&P 500"].set_index("part")
        line = []
        for year in spot.index:
            line.append("%s: %.1f / %.1f / %.1f / %.1f%%" % (year, 100 * spot["growth"][year], 100 * simple["growth"].get(year, np.nan),
                                                             100 * forward["growth"].get(year, np.nan), 100 * index["growth"][year]))
        print("growth", period, "|", " | ".join(line))

    cases = pd.concat([count_cases("exp"), count_cases("simple")])
    cases.to_csv(RESULTS + "cases.csv", index=False)
    print("\nThe special cases")
    print(cases[cases["version"] == "exp"].drop(columns=["version"]).set_index(["period", "fill"]).T.round(4).to_string())          # .T turns rows and columns around


if __name__ == "__main__":                     # only when the file is started, not when it is imported
    main()
