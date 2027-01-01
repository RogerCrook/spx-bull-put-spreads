"""Reconcile daily accounts and the published workbook. Run from the repository root.

Read existing logs only. We take contract selection and quantities as given.
We recalculate fills, marks, interest, realised profit and loss and crash loss.
Only aggregate results are printed. A failed comparison stops the check.
"""

import csv
import math
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean, stdev

from openpyxl import load_workbook
import pandas as pd

RUNS = Path("C:/Dokumente/Masterarbeit_local/spot/runs")
RESULTS = Path("Backtests/Alprime_Strategy/work/spot/results/exp")
BOOK = Path("Backtests/Files_for_Alprime/Alprime_Strategy.xlsx")
PERIODS = {"2003-2011": "cobweb", "2010-2012": "optionsdx",
           "2012-2019": "cboe", "2020-2026": "cboe"}
START = 10_000_000
CENT = 0.01
TOL = 1e-9


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rows(file):
    # DictReader uses the column names as keys. Stream even the largest log one row at a time.
    with open(file, encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def rates_and_index():
    rates = {}
    for file in ["DGS_2002-12-31_to_2011-11-30", "DGS3MO"]:
        for row in rows(Path("Data/03_treasury_bills") / (file + ".csv")):
            if row["DGS3MO"] not in ("", "."):
                rates[date.fromisoformat(row["observation_date"])] = float(row["DGS3MO"]) / 100
    closes = {}
    for file in ["SP500TR_daily_2002-2012", "SP500TR_daily"]:
        for row in rows(Path("Data/09_total_return") / (file + ".csv")):
            day = date.fromisoformat(row["Date"][:10])
            value = float(row["tr_close"])
            require(day not in closes or closes[day] == value, "Inconsistent index history")
            closes[day] = value
    return rates, closes


def quote_pairs(run):
    # Each event has a sold put followed by a bought put. Check this before pairing them.
    records = rows(RUNS / ("quotes_exp_" + run + ".csv"))
    events = defaultdict(list)  # each date starts with an empty list
    for sold in records:
        bought = next(records, None)
        require(bought is not None and sold["leg"] == "short" and bought["leg"] == "long", "Missing leg")
        for field in ["time", "root", "expiration", "kind", "action"]:
            require(sold[field] == bought[field], "Inconsistent quote pair")
        if sold["action"] in ["skipped (broken)", "not opened (broken)"]:
            continue
        day = date.fromisoformat(sold["time"][:10])
        events[day].append((sold, bought))
    return events


def account(period, fill, dates, bills):
    run = PERIODS[period] + "_" + period + "_" + fill
    share = 0 if fill == "mid" else 0.25
    events = quote_pairs(run)
    trades = list(rows(RUNS / ("trades_exp_" + run + ".csv")))
    sizes = {r["entry_time"]: int(r["n_spreads"]) for r in trades}
    held = {r["date"]: r for r in rows(RUNS / ("positions_exp_" + run + ".csv"))}
    equity = list(rows(RESULTS / ("equity_" + run + ".csv")))
    require([r["date"] for r in equity] == [str(d) for d in dates], "Different trading calendar")
    require(set(events).issubset(dates), "Unexpected event date")
    cash = START
    number = 0
    closed = 0
    credit = mark = width = 0.0
    values, delta, crash = [], [], []
    for day, bill, saved in zip(dates, bills, equity):
        # The opening balance earns interest. Today's trades cannot change this amount.
        interest = cash * bill
        for sold, bought in events[day]:
            sb, sa = float(sold["bid"]), float(sold["ask"])
            lb, la = float(bought["bid"]), float(bought["ask"])
            midpoint = (sb + sa - lb - la) / 2
            cost = share * ((sa - sb) + (la - lb)) / 2
            pair = sold["root"], sold["expiration"], sold["strike"], bought["strike"]
            action = sold["action"]
            if sold["kind"] == "entry":
                require(number == 0 and action == "opened", "Overlapping positions")
                # A final position has no completed trade. Its quantity is in the closing inventory.
                if sold["time"] in sizes:
                    number = sizes[sold["time"]]
                else:
                    number = int(held[str(day)]["n_spreads"])
                contract = pair
                width = float(sold["strike"]) - float(bought["strike"])
                credit = midpoint - cost
            else:
                require(number > 0 and pair == contract, "Wrong position")
                if action:
                    profit = 100 * number * (credit - midpoint - cost)
                    trade = trades[closed]
                    require(trade["exit_time"] == sold["time"] and trade["reason"] == action, "Wrong exit")
                    require(abs(profit - float(trade["pnl_dollars"])) < CENT, "Profit differs")
                    cash += profit
                    closed += 1
                    number = 0
            mark = midpoint
        cash += interest
        value = cash + 100 * number * (credit - mark)
        require((str(day) in held) == (number > 0), "Inventory differs")
        require(abs(interest - float(saved["interest_today"])) < CENT, "Interest differs")
        require(abs(cash - float(saved["capital"])) < CENT, "Capital differs")
        require(abs(value - START - float(saved["total_pnl"])) < CENT, "Account value differs")
        values.append(value)
        # Compare delta with the saved daily series. We do not infer index levels from the option marks.
        delta.append(float(saved["portfolio_delta"]))
        crash.append(100 * number * (width - mark) / value)
    require(closed == len(trades), "Unmatched exit")
    return values, delta, crash


def measures(values, bills, dates):
    # The initial balance is also a possible high for drawdown purposes.
    high = START
    fall = 0
    returns = []
    before = START
    for value in values:
        returns.append(value / before - 1)
        high = max(high, value)
        fall = min(fall, value / high - 1)
        before = value

    def sharpe(first, end):
        # A slice includes first but leaves out end.
        r = returns[first:end]
        if stdev(r) == 0:
            return None
        return math.sqrt(252) * (fmean(r) - fmean(bills[first:end])) / stdev(r)

    n = len(dates)
    summary = [values[-1], (values[-1] / START)**(252 / n) - 1,
               stdev(returns) * math.sqrt(252), sharpe(0, n), fall]
    result = {"Daily returns": returns, "Summary": summary}
    for kind in ["30 days", "years"]:
        # Group the trading dates by calendar year or complete 30-day interval.
        groups = defaultdict(list)
        for i, day in enumerate(dates):
            key = day.year
            if kind == "30 days":
                key = (day - dates[0]).days // 30
                if dates[0] + timedelta(days=30 * key + 29) > dates[-1]:
                    continue
            groups[key].append(i)
        gains, ratios, spans = [], [], []
        for group in groups.values():
            first, last = group[0], group[-1]
            spans.append((dates[first], dates[last]))
            gains.append(math.prod(1 + r for r in returns[first:last + 1]) - 1)
            ratios.append(sharpe(first, last + 1))
        result["Return " + kind] = gains
        result["Sharpe " + kind] = ratios
        result[kind] = spans
        summary.append(fmean(gains))
    # A dated pandas series permits windows in calendar days, including their right endpoint only.
    series = pd.Series(returns, index=pd.to_datetime(dates))
    for window in [30, 365]:
        vol = series.rolling(str(window) + "D").std(ddof=1) * math.sqrt(252)
        result[window] = [v if (day - dates[0]).days >= window - 1 else None
                          for day, v in zip(dates, vol)]
    return result


def compare(book, period, dates, series):
    count = 0
    for sheet in ["Summary", "Daily returns", "Return 30 days", "Return years",
                  "Sharpe 30 days", "Sharpe years", "Volatility", "Delta", "Crash loss"]:
        selected = book[sheet][period]
        fields = [sheet]
        if sheet == "Volatility":
            fields = [30, 365]
        require(len(selected) == len(series[0][fields[0]]), sheet + " row count")
        for i, row in enumerate(selected):
            start = 2
            if sheet.startswith(("Return ", "Sharpe ")):
                kind = sheet.split(" ", 1)[1]
                require((row[2].date(), row[3].date()) == series[0][kind][i], sheet + " dates")
                start = 4
            elif sheet != "Summary":
                require(row[2].date() == dates[i], sheet + " date")
                start = 3
            column = start
            for key in fields:
                for one in series:
                    if key not in one:  # The index has no portfolio delta or crash loss.
                        continue
                    expected = one[key][i]
                    actual = row[column]
                    column += 1
                    message = period + " " + sheet + " row " + str(i + 1) + ", column " + str(column)
                    if expected is None:
                        require(actual is None, message)
                    else:
                        tolerance = CENT if sheet == "Summary" and i == 0 else TOL
                        require(actual is not None and abs(actual - expected) < tolerance, message)
                        count += 1
    return count


def main():
    rates, closes = rates_and_index()
    calendar = sorted(closes)
    book = {}
    workbook = load_workbook(BOOK, read_only=True)
    for sheet in workbook:
        if sheet.title.startswith("Figure "):
            continue
        book[sheet.title] = defaultdict(list)
        # Skip the explanation and column headings. values_only gives us the underlying numbers.
        for row in sheet.iter_rows(min_row=4, values_only=True):
            require(row[0] in PERIODS, "Unexpected period")
            book[sheet.title][row[0]].append(row)
    workbook.close()
    total = days = 0
    for period in PERIODS:
        dates = [d for d in calendar if int(period[:4]) <= d.year <= int(period[-4:]) and d <= date(2026, 8, 14)]
        prior = calendar[calendar.index(dates[0]) - 1]
        benchmark = [START * closes[day] / closes[prior] for day in dates]
        bills = [0.0]
        for previous, day in zip(dates, dates[1:]):
            # Use the most recent observation available on or before this date.
            stamp = day
            while stamp not in rates and stamp >= previous - timedelta(days=30):
                stamp -= timedelta(days=1)
            bills.append((1 + rates[stamp] * 91 / 365)**((day - previous).days / 91) - 1)
        series = []
        for fill in ["mid", "f025"]:
            values, delta, crash = account(period, fill, dates, bills)
            report = measures(values, bills, dates)
            report["Delta"] = delta
            report["Crash loss"] = crash
            report["Summary"].extend([fmean(delta), fmean(crash), max(crash)])
            series.append(report)
        index = measures(benchmark, bills, dates)
        index["Summary"].extend([None, None, None])
        series.append(index)
        count = compare(book, period, dates, series)
        print(period, "days per run", len(dates), "numeric cells", count, flush=True)
        days += 2 * len(dates)
        total += count
    print("Account values checked", days, "| workbook numbers checked", total)


if __name__ == "__main__":
    main()
