"""
CHECK THE RUNS WITH SPOT AGAINST THE RULES (24 December 2026)

What this file is for:
    This check uses the logged quotes, volatility file and calendar.
    It checks the targets of completed positions. It does not search the
    full chain again for the nearest strikes or the first sufficient width.

    For every completed position:
      strikes  : the target of the sold put is S * exp(-sigma * sqrt(tau)) (version "exp") or S * (1 - sigma * sqrt(tau))
                 (version "simple"), that of the bought put lies `gap` * S below,
                 and sigma is the value of the volatility file for this expiry and check
      expiry   : 30 to 90 days, in stress 60 to 90, and no shorter expiry with a volatility was passed over
                 (if one was, it is counted: then its spread could not be built)
      stress   : the 30-day volatility worked out again, compared with the threshold of the day
      size     : n = 0.3 * C / (100 * delta * S), rounded, with C from the closed positions and the interest
      fill     : credit and closing price from the logged bid and ask with the share f
      exit     : on the right side of 0.40 / 0.20 or the time limit, and inside the trading hours
      deficit  : L from the profits and losses before, and the gap that follows from it
    For logged, usable observations in trading hours up to the last completed exit,
    check the exit conditions when a position was kept.

Data licence: it prints only the number of cases that break a rule, never a quote or a trade.

HOW TO RUN IT (from the main folder)
    python -B Backtests/Alprime_Strategy/work/spot/check_spot.py exp cboe_2012-2019_mid
    (or several names, or "all" for all eight runs)
"""

import sys

import numpy as np
import pandas as pd


# ----------------------------------------------------------------- settings

RUNS = "C:/Dokumente/Masterarbeit_local/spot/runs/"              # the logs of the runs, this computer only
VOLATILITY = {"cboe": ["Data/13_atm_vol_spot.csv", "Data/14_vol30_spot.csv"],
              "cobweb": ["Data/12_cobweb/atm_vol_spot.csv", "Data/12_cobweb/vol30_spot.csv"],
              "optionsdx": ["Data/11_optionsdx/atm_vol_spot.csv", "Data/11_optionsdx/vol30_spot.csv"]}
OLD_DATA = "C:/Dokumente/Masterarbeit_local/test_2003-2011/alprime/"
PRICES = {"cboe": "Data/04_greeks", "cobweb": OLD_DATA + "cobweb/puts", "optionsdx": OLD_DATA + "optionsdx/puts"}
INDEX_PUTS = "C:/Dokumente/Masterarbeit_local/spot/index_puts"
ALL = ["cobweb_2003-2011_mid", "cobweb_2003-2011_f025", "optionsdx_2010-2012_mid", "optionsdx_2010-2012_f025",
       "cboe_2012-2019_mid", "cboe_2012-2019_f025", "cboe_2020-2026_mid", "cboe_2020-2026_f025"]
START = 10_000_000.0                           # dollars
CENT = 0.01                                    # two dollar amounts are the same if they differ by less than a cent
TINY = 1e-6                                    # the same for index points and deltas


# ----------------------------------------------------------------- helpers

def thirty_day_volatility(rows):
    """
    The 30-day volatility of one check from its expiries (columns dte, atm_iv): total variance on a straight line
    between the two expiries around 30 days, or the nearest expiry if it is at most 21 days away, or None.
    """

    mean = rows.groupby("dte")["atm_iv"].mean()                  # the same days left: averaged. Sorted by days
    days = list(mean.index)
    below = [d for d in days if d <= 30]       # the expiries up to 30 days
    above = [d for d in days if d >= 30]       # the expiries from 30 days on
    if len(below) == 0 or len(above) == 0:
        nearest = min(days, key=lambda d: abs(d - 30))           # the day number with the smallest distance to 30
        if abs(nearest - 30) <= 21:
            return mean[nearest]
        return None
    low = below[-1]                            # [-1] = the last one
    high = above[0]
    if low == high:                            # an expiry with exactly 30 days
        return mean[low]
    variance_low = mean[low] ** 2 * low        # sigma^2 * days (the 365 cancels out)
    variance_high = mean[high] ** 2 * high
    variance = variance_low + (variance_high - variance_low) * (30 - low) / (high - low)
    return (variance / 30) ** 0.5


def new_deficit(deficit, profit):
    """L after a position is closed, in dollars."""

    if profit < 0:
        return -profit
    return max(deficit - profit, 0.0)


# ----------------------------------------------------------------- one run

def check_run(name, version):
    """All checks of one run. version: "exp" or "simple". Prints how many cases break each group of rules."""

    source = name.split("_")[0]                # "cboe"
    share = 0.25 if name.endswith("f025") else 0.0               # the fill
    trades = pd.read_csv(RUNS + "trades_" + version + "_" + name + ".csv", float_precision="round_trip")       # exact decimals
    equity = pd.read_csv(RUNS + "equity_" + version + "_" + name + ".csv", float_precision="round_trip")
    quotes = pd.read_csv(RUNS + "quotes_" + version + "_" + name + ".csv", float_precision="round_trip")
    sigma_file, daily_file = VOLATILITY[source]
    sigmas = pd.read_csv(sigma_file, float_precision="round_trip")
    daily = pd.read_csv(daily_file, float_precision="round_trip")
    entry_times = set(trades["entry_time"])
    at_entries = sigmas[sigmas["quote_datetime"].isin(entry_times)]            # only the checks we need
    by_time = {}                               # check -> its expiries
    for when, rows in at_entries.groupby("quote_datetime"):
        by_time[when] = rows.sort_values(["dte", "root"])

    # the quotes at the opening and at the closing: (check, "entry" or "held", leg) -> row
    acted = quotes[quotes["action"].notna() & (quotes["action"] != "")]
    quote_of = {}
    for row in acted.itertuples():
        quote_of[(row.time, row.kind, row.leg, row.root, row.expiration, row.strike)] = row

    capital_evening = dict(zip(equity["date"], equity["capital"]))             # C at the end of each day
    days = list(equity["date"])
    evening_before = {}                        # date -> C at the end of the trading day before
    for i in range(len(days)):
        evening_before[days[i]] = START if i == 0 else capital_evening[days[i - 1]]

    wrong = {"strikes": 0, "sigma": 0, "expiry": 0, "passed over": 0, "stress": 0, "size": 0, "capital": 0, "fill": 0,
             "exit": 0, "hours": 0, "deficit": 0, "gap": 0, "profit": 0}
    deficit = 0.0
    closed_today = {}                          # date -> profits of the positions closed on it so far
    for t in trades.itertuples():
        date = t.entry_time[:10]
        S = t.spot0
        tau = t.dte0 / 365.0

        # strikes and sigma
        gap = 0.0676 if np.isnan(t.gap_used) else t.gap_used     # the column is empty for a normal opening
        target = S * np.exp(-t.atm_iv0 * tau ** 0.5)             # one standard deviation of the log return below S
        if version == "simple":
            target = S * (1 - t.atm_iv0 * tau ** 0.5)
        if abs(t.target_short - target) > TINY or abs(t.target_long - (t.target_short - gap * S)) > TINY:
            wrong["strikes"] += 1
        rows = by_time[t.entry_time]
        mine = rows[(rows["root"] == t.root) & (rows["expiration"] == t.expiration)]
        if len(mine) != 1 or mine["atm_iv"].iloc[0] != t.atm_iv0 or abs(mine["strike"].iloc[0] / S - 1) > 0.02:
            wrong["sigma"] += 1

        # stress and expiry
        volatility = thirty_day_volatility(rows)
        past = daily[daily["date"] < date]["vol30"].values[-252:]              # the last 252 daily values before this day
        stress = len(past) == 252 and volatility > np.percentile(past, 80)
        if stress != (t.stress == True):       # an empty flag counts as no stress
            wrong["stress"] += 1
        shortest = 60 if stress else 30
        if not shortest <= t.dte0 <= 90:
            wrong["expiry"] += 1
        for other in rows.itertuples():        # sorted: shortest first, SPX before SPXQ before SPXW
            if other.root == t.root and other.expiration == t.expiration:
                break
            if shortest <= other.dte <= 90:    # an earlier expiry that was not taken
                wrong["passed over"] += 1

        # the capital and the size
        capital = evening_before[date] + closed_today.get(date, 0.0)
        if abs(capital - t.capital_at_entry) > CENT:
            wrong["capital"] += 1
        sold = quote_of[(t.entry_time, "entry", "short", t.root, t.expiration, t.strike_short)]
        bought = quote_of[(t.entry_time, "entry", "long", t.root, t.expiration, t.strike_long)]
        delta = bought.delta - sold.delta      # of one spread
        n = max(1, round(0.3 * t.capital_at_entry / (100 * delta * S)))
        if n != t.n_spreads or n * 100 * (t.strike_short - t.strike_long - t.credit / n) > t.capital_at_entry:
            wrong["size"] += 1

        # the fill at the opening and at the closing
        credit = (sold.bid + sold.ask) / 2 - share * (sold.ask - sold.bid) / 2 - (bought.bid + bought.ask) / 2 \
            - share * (bought.ask - bought.bid) / 2
        if abs(credit * n - t.credit) > 1e-4 * n:                # the middle prices of the data are rounded
            wrong["fill"] += 1
        if t.reason != "settled":
            sold = quote_of[(t.exit_time, "held", "short", t.root, t.expiration, t.strike_short)]
            bought = quote_of[(t.exit_time, "held", "long", t.root, t.expiration, t.strike_long)]
            cost = (sold.bid + sold.ask) / 2 + share * (sold.ask - sold.bid) / 2 - (bought.bid + bought.ask) / 2 \
                + share * (bought.ask - bought.bid) / 2
            if abs(cost * n - t.cost) > 1e-4 * n:
                wrong["fill"] += 1
            # the exit: loss before profit before time
            now = 100 * n * (bought.delta - sold.delta) * t.spot_exit / t.capital_at_entry
            time_is_up = t.dte_exit <= max(0.5 * t.dte0, 10)
            expected = "loss" if now >= 0.40 else "profit" if now <= 0.20 else "gamma" if time_is_up else "none"
            if expected != t.reason:
                wrong["exit"] += 1
        if abs((t.credit - t.cost) * 100 - t.pnl_dollars) > CENT:
            wrong["profit"] += 1

        # the trading hours (Cboe: 10:00 to 15:45, or 12:45 on early-close days)
        if source == "cboe":
            for when in [t.entry_time, t.exit_time]:
                last = "12:45:00" if equity_last[when[:10]] == "13:15:00" else "15:45:00"
                if not "10:00:00" <= when[11:] <= last:
                    wrong["hours"] += 1

        # the deficit and the gap that follows from it
        if abs(deficit - t.deficit_at_entry) > CENT:
            wrong["deficit"] += 1
        enough = t.credit * 100 >= t.target_credit * 100 + t.deficit_at_entry - CENT
        if deficit == 0 and gap != 0.0676:
            wrong["gap"] += 1
        if deficit > 0 and not (enough or round(gap, 6) == 0.135):             # not enough: only the widest gap is allowed
            wrong["gap"] += 1
        deficit = new_deficit(deficit, t.pnl_dollars)
        exit_date = t.exit_time[:10]
        closed_today[exit_date] = closed_today.get(exit_date, 0.0) + t.pnl_dollars

    print(version, name, "| positions", len(trades), "| cases that break a rule:", wrong)

    # ---- no exit was missed: every check with an open position, worked out from the logged quotes
    held = quotes[quotes["kind"] == "held"]
    short = held[held["leg"] == "short"].reset_index(drop=True)                # the two legs are always written in pairs
    long = held[held["leg"] == "long"].reset_index(drop=True)
    if len(short) != len(long):
        raise ValueError("Unpaired legs in the quote log")
    for column in ["time", "root", "expiration", "action"]:
        # equals also treats two missing action labels as equal.
        if not short[column].equals(long[column]):
            raise ValueError("Inconsistent quote pair")
    entries = trades[["entry_time", "exit_time", "n_spreads", "capital_at_entry", "dte0", "root", "expiration", "strike_short", "strike_long"]]
    missed = 0
    looked_at = 0
    spot_of = spots(source)
    place = 0                                  # the position we are in
    for sold, bought in zip(short.itertuples(), long.itertuples()):
        while place < len(entries) and sold.time > entries["exit_time"].iloc[place]:
            place = place + 1
        if place == len(entries):              # the position still open at the end: not in the table of the trades
            break
        position = entries.iloc[place]
        if not position["entry_time"] < sold.time <= position["exit_time"]:
            raise ValueError("Observation outside the assigned cycle")
        if (sold.root != position["root"] or sold.expiration != position["expiration"]
                or sold.strike != position["strike_short"] or bought.strike != position["strike_long"]):
            raise ValueError("Logged contracts differ from the completed cycle")
        action = "" if isinstance(sold.action, float) else sold.action         # an empty cell is read as a number (nan)
        if action != "":                       # closed here, or skipped because of a broken quote
            continue
        date, time = sold.time[:10], sold.time[11:]
        if source == "cboe" and not "10:00:00" <= time <= ("12:45:00" if equity_last[date] == "13:15:00" else "15:45:00"):
            continue                           # outside the trading hours nothing may be closed
        looked_at = looked_at + 1
        if sold.time not in spot_of:           # no expiry has a volatility at this check: read the price file
            spot_of.update(spots_of_month(source, date[:7]))
        now = 100 * position["n_spreads"] * (bought.delta - sold.delta) * spot_of[sold.time] / position["capital_at_entry"]
        left = (pd.Timestamp(position["expiration"]) - pd.Timestamp(date)).days
        if now >= 0.40 or now <= 0.20 or left <= max(0.5 * position["dte0"], 10):
            missed = missed + 1
    print("   checks with an open position inside the hours:", looked_at, "| missed exits:", missed)

    # ---- the account: closed positions + interest + open position at mid
    total = equity["realised"] + equity["unrealised"] + equity["interest_total"]
    print("   account: largest difference of the sum of its parts:", round((total - equity["total_pnl"]).abs().max(), 6),
          "| closed profits against the positions:", round(abs(equity["realised"].iloc[-1] - trades["pnl_dollars"].sum()), 6))


def spots(source):
    """The index at every check: a dictionary check -> S, from the volatility file (it has at least one expiry at each check)."""

    table = pd.read_csv(VOLATILITY[source][0], usecols=["quote_datetime", "spot"], float_precision="round_trip")
    table = table.drop_duplicates("quote_datetime")
    return dict(zip(table["quote_datetime"], table["spot"]))


def spots_of_month(source, month):
    """The same from the price file of one month, for a check at which no expiry has a volatility."""

    table = pd.read_csv(PRICES[source] + "/spx_" + month + ".csv", usecols=["quote_datetime", "spot"], float_precision="round_trip")
    if source == "cboe":                       # the expiries without a forward are in a file of their own
        extra = pd.read_csv(INDEX_PUTS + "/spx_" + month + ".csv", usecols=["quote_datetime", "spot"], float_precision="round_trip")
        table = pd.concat([table, extra])      # one table under the other
    table = table.drop_duplicates("quote_datetime")
    return dict(zip(table["quote_datetime"], table["spot"]))


# ----------------------------------------------------------------- the work

# date -> last snapshot of the day, "16:15:00" or "13:15:00" (only used for the Cboe data)
calendar = pd.read_csv("C:/Dokumente/Masterarbeit_local/spot/sessions_cboe.csv")
equity_last = dict(zip(calendar["date"], calendar["last_check"]))

if __name__ == "__main__":
    names = sys.argv[2:]                       # the first word is the version
    if names == ["all"]:
        names = ALL
    for one in names:
        check_run(one, sys.argv[1])
