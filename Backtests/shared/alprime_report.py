"""Reporting functions for Alprime's strategy.

For the spot version use Backtests/Alprime_Strategy/work/spot/report_spot.py figures.
It uses the functions below to calculate returns, Sharpe ratios and volatility,
draw the figures and write their values to Excel. Both execution assumptions
use the same S&P 500 total return index.

The standalone program at the end of this file reads the earlier runs with
strikes based on the forward. Running it would overwrite the current reports.
"""

import csv                                   # reads the CSV files row by row
import math                                  # math.sqrt: the square root
import os                                    # os.makedirs: makes the chart folders
from datetime import date                    # turns "2012-01-03" into a date

import matplotlib
matplotlib.use("Agg")                        # draw into files only, no window on the screen
import matplotlib.pyplot as plt              # the charts
from openpyxl import Workbook                # openpyxl writes Excel files (.xlsx)
from openpyxl.styles import Alignment, Font, PatternFill   # how a cell looks
from openpyxl.utils import get_column_letter               # 1 -> "A", 2 -> "B", ...


# ---- settings ---------------------------------------------------------------------

RESULTS = "Backtests/Alprime_Strategy/work/results/alprime/"          # the four runs
FIGURES = "Backtests/Alprime_Strategy/figures/"       # the charts go here
EXCEL_FILE = "Backtests/Alprime_Strategy/Alprime_Strategy.xlsx"   # the Excel file
INDEX_FILE = "Data/09_total_return/SP500TR_daily.csv"    # the S&P 500 with dividends (total return)
ATM_FILE = "Data/05_atm_vol.csv"             # only used for the index S at every snapshot

PERIODS = ["2012-2019", "2020-2026"]         # each run starts with $10M
FILLS = ["mid", "f025"]                      # the ending of the run names
FILL_TEXT = {"mid": "mid", "f025": "f = 0.25"}

START_VALUE = 10_000_000.0                   # dollars
MULTIPLIER = 100.0                           # one index point is worth 100 dollars per option
DAYS_PER_YEAR = 252.0                        # trading days in a year
BLOCK_DAYS = 30                              # calendar days in a block
TARGET_DELTA, EXIT_LOSS_AT, EXIT_PROFIT_AT = 0.3, 0.40, 0.20     # drawn as lines in the delta chart
SHARPE_LIMIT = 10.0                          # bars beyond +-10 are cut in the chart (a choice), not in Excel

BLUE, VIOLET = "#3fa3d9", "#7a5bd6"          # the strategy, the S&P 500 (as in the earlier charts)
TEXT, TEXT_2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"

# what differs from strategy to strategy in the figures (a dictionary: key -> value)
LOOK = {
    "name": "Alprime Strategy",              # the name in the legends
    "note": ("Alprime Strategy: 60-day stress rule, entry delta 0.3, exits 0.20 / 0.40, opening and closing only from 10:00 "
             "to 15:45,\nP&L reinvested from $10M, "),                    # the note under every figure
    "levels": [(EXIT_PROFIT_AT, "--"), (TARGET_DELTA, "-"), (EXIT_LOSS_AT, "--")],   # lines in the delta figure
    "delta_note": ("Lines: entry 0.3, exits 0.20 and 0.40 (traded only until 15:45, so the delta at the end of the day can "
                   "lie outside them)."),
    "crash_note": ("the most the position could still lose if the S&P fell below the bought put\nand stayed there until expiry, "
                   "in % of the value (0: no position)."),
    "sharpe_file": "3_sharpe_ratio.png",     # the file name of the Sharpe figure
}


# ---- step 1: read -----------------------------------------------------------------

def read_rows(path):
    """All rows of a CSV file as a list of dictionaries (column name -> text)."""
    with open(path, "r", newline="") as handle:
        return list(csv.DictReader(handle))  # DictReader: each row as {column: value}


def to_date(text):
    """'2012-01-31' -> a date."""
    return date(int(text[0:4]), int(text[5:7]), int(text[8:10]))


def read_spot():
    """The index S at every snapshot: "YYYY-MM-DD HH:MM:SS" -> S."""
    spot = {}
    with open(ATM_FILE, "r", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["quote_datetime"] not in spot:            # every row of one snapshot has the same S
                spot[row["quote_datetime"]] = float(row["spot"])
    return spot


def read_run(period, fill):
    """
    The daily numbers of one run, as a dictionary of lists (one entry per trading day):
    days (text), returns, bills, values, crash.
    """
    run = {"days": [], "returns": [], "bills": [], "values": [], "crash": []}
    value_before = START_VALUE               # V(t-1), dollars
    for row in read_rows(RESULTS + "equity_alprime_" + period + "_" + fill + ".csv"):
        value = START_VALUE + float(row["total_pnl"])                    # V(t), dollars
        run["days"].append(row["date"])
        run["values"].append(value)
        run["returns"].append(value / value_before - 1.0)
        base = float(row["interest_base"])   # the capital that earned today's interest (0 on the first day)
        if base > 0:
            run["bills"].append(float(row["interest_today"]) / base)
        else:
            run["bills"].append(0.0)
        # margin + open profit = 100 * (n * width - value of the spreads), dollars; 0 with no position
        run["crash"].append((float(row["margin"]) + float(row["unrealised"])) / value)
        value_before = value
    return run


def read_index(days, bills):
    """The S&P 500 with dividends on the same days, from $10M, in the same form as read_run."""
    closes = {}                              # date -> total-return close
    for row in read_rows(INDEX_FILE):
        closes[row["Date"]] = float(row["tr_close"])
    all_days = sorted(closes)                # every date of the index file, in order
    close_before = closes[all_days[all_days.index(days[0]) - 1]]         # the close before the first day
    index = {"days": days, "returns": [], "bills": bills, "values": []}
    value = START_VALUE
    for day in days:
        day_return = closes[day] / close_before - 1.0
        value = value * (1.0 + day_return)
        index["returns"].append(day_return)
        index["values"].append(value)
        close_before = closes[day]
    return index


# ---- step 2: compute --------------------------------------------------------------

def average(numbers):
    """The plain average of a list of numbers."""
    return sum(numbers) / len(numbers)


def median(numbers):
    """The middle number after sorting (with an even count the average of the two middle ones)."""
    ordered = sorted(numbers)
    middle = len(ordered) // 2               # //: whole-number division
    if len(ordered) % 2 == 1:                # %: the remainder, 1 means an odd count
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def volatility_of(returns):
    """The sample standard deviation (dividing by N - 1) of daily returns * sqrt(252), as a fraction per year."""
    mean = average(returns)
    squares = 0.0
    for one in returns:
        squares = squares + (one - mean) ** 2
    return math.sqrt(squares / (len(returns) - 1)) * math.sqrt(DAYS_PER_YEAR)


def sharpe_of(returns, bills):
    """(average return - average T-bill return) * 252 / volatility, or None if nothing moved."""
    volatility = volatility_of(returns)
    if volatility == 0:
        return None
    return (average(returns) - average(bills)) * DAYS_PER_YEAR / volatility


def block_ranges(days):
    """The complete blocks of 30 calendar days from the first day: a list of (first, last) list positions."""
    start = to_date(days[0]).toordinal()     # toordinal: a date as a running day number
    end = to_date(days[-1]).toordinal()
    groups = {}                              # block number -> list positions of its trading days
    for position in range(len(days)):
        block = (to_date(days[position]).toordinal() - start) // BLOCK_DAYS
        if block not in groups:
            groups[block] = []
        groups[block].append(position)
    ranges = []
    for block in sorted(groups):
        last_calendar_day = start + (block + 1) * BLOCK_DAYS - 1
        if last_calendar_day <= end:         # only blocks that are complete
            ranges.append((groups[block][0], groups[block][-1]))
    return ranges


def year_ranges(days):
    """The calendar years: a list of (first, last) list positions."""
    ranges = []
    first = 0
    for position in range(len(days)):
        # a year ends at the last day, or where the next day is in another year ([:4] = "2012")
        if position == len(days) - 1 or days[position + 1][:4] != days[position][:4]:
            ranges.append((first, position))
            first = position + 1
    return ranges


def period_measures(series, ranges):
    """Return and Sharpe ratio of every (first, last) range: two lists."""
    returns = []
    sharpes = []
    for first, last in ranges:
        value_before = START_VALUE           # the value at the end of the day before the range
        if first > 0:
            value_before = series["values"][first - 1]
        returns.append(series["values"][last] / value_before - 1.0)
        sharpes.append(sharpe_of(series["returns"][first:last + 1], series["bills"][first:last + 1]))
    return returns, sharpes


def rolling_volatility(series, window):
    """Per day the volatility of the last `window` calendar days, None while the window is not complete."""
    result = []
    numbers = []                             # the dates as running day numbers
    for day in series["days"]:
        numbers.append(to_date(day).toordinal())
    first = 0                                # list position of the first trading day in the window
    for position in range(len(numbers)):
        window_start = numbers[position] - window + 1
        if window_start < numbers[0]:        # the window would begin before the first day
            result.append(None)
            continue
        while numbers[first] < window_start:
            first = first + 1
        result.append(volatility_of(series["returns"][first:position + 1]))
    return result


def largest_fall(values):
    """The largest fall of the value from an earlier high, as a negative fraction."""
    high = START_VALUE
    worst = 0.0
    for value in values:
        high = max(high, value)
        worst = min(worst, value / high - 1.0)
    return worst


# ---- step 2b: the delta, worked out from the run's quote log (as bookl_delta_chart.py) ----

def spread_delta(rows, kind):
    """The delta of one spread from the two legs of one kind ("held" or "entry"): bought - sold."""
    legs = {}
    for row in rows:
        if row["kind"] == kind:
            legs[row["leg"]] = float(row["delta"])           # "short" = sold put, "long" = bought put
    return legs["long"] - legs["short"]


def action_of(rows, kind):
    """What the backtest did at a snapshot with the rows of one kind, or None if there are none."""
    for row in rows:
        if row["kind"] == kind:
            return row["action"]
    return None


def daily_delta(period, fill, run, spot):
    """The portfolio delta at the last snapshot of every day, after any trade there (0 = no position)."""
    ending = "alprime_" + period + "_" + fill + ".csv"
    trades = read_rows(RESULTS + "trades_" + ending)
    by_entry = {}                            # entry time -> the trade opened then
    by_exit = {}                             # exit time -> the trade closed then
    closed_pnl = 0.0
    for trade in trades:
        by_entry[trade["entry_time"]] = trade
        by_exit[trade["exit_time"]] = trade
        closed_pnl = closed_pnl + float(trade["pnl_dollars"])
    groups = {}                              # snapshot -> its rows of the quote log
    for row in read_rows(RESULTS + "quotes_" + ending):
        if row["time"] not in groups:
            groups[row["time"]] = []
        groups[row["time"]].append(row)
    interest_at = {}                         # day -> all interest up to its end
    for row in read_rows(RESULTS + "equity_" + ending):
        interest_at[row["date"]] = float(row["interest_total"])

    n_spreads = 0
    capital = START_VALUE
    by_day = {}                              # day -> the delta at its last snapshot looked at
    largest_gap = 0.0                        # check: against the delta the run logged at the exits
    for when in sorted(groups):              # the times as text sort in the order of time
        rows = groups[when]
        held = action_of(rows, "held")
        entry = action_of(rows, "entry")
        if held is not None and held != "skipped (broken)":
            delta = MULTIPLIER * n_spreads * spread_delta(rows, "held") * spot[when] / capital
            if held != "":                   # closed here ("loss", "profit" or "gamma")
                largest_gap = max(largest_gap, abs(delta - float(by_exit[when]["capital_delta_exit"])))
                delta = 0.0
            by_day[when[:10]] = delta
        if entry == "opened":
            one_spread = spread_delta(rows, "entry")
            if when in by_entry:             # n and C from the trade's own record
                n_spreads = float(by_entry[when]["n_spreads"])
                capital = float(by_entry[when]["capital_at_entry"])
            else:                            # the position still open at the end is not in the trade log:
                before = run["days"][run["days"].index(when[:10]) - 1]   # the day before the entry
                capital = START_VALUE + closed_pnl + interest_at[before]
                n_spreads = round(TARGET_DELTA * capital / (MULTIPLIER * one_spread * spot[when]))
            by_day[when[:10]] = MULTIPLIER * n_spreads * one_spread * spot[when] / capital
        if entry == "not opened (broken)":
            by_day[when[:10]] = 0.0

    result = []
    last = 0.0                               # before the first entry: no position
    for day in run["days"]:
        if day in by_day:
            last = by_day[day]
        result.append(last)                  # a day without a look at the position keeps the day before's value
    print("   delta check: largest gap to the delta logged at the exits %.9f" % largest_gap)
    return result


# ---- step 3: the figures -----------------------------------------------------------

def style(panel):
    """Quiet axes: a light grid behind the data, no frame at the top and right."""
    panel.set_facecolor(SURFACE)
    panel.grid(axis="y", color=GRID, linewidth=0.8)
    panel.set_axisbelow(True)                # the grid behind the data
    for side in ["top", "right"]:
        panel.spines[side].set_visible(False)
    panel.tick_params(colors=TEXT_2, labelsize=9)


def mean_text(name, numbers, unit):
    """E.g. 'Strategy: mean 0.35%, median 0.60%'. unit is "%" (the numbers are fractions) or ""."""
    known = []                               # without the empty values
    for number in numbers:
        if number is not None:
            known.append(number)
    factor = 100.0 if unit == "%" else 1.0
    return "%s: mean %.2f%s, median %.2f%s" % (name, factor * average(known), unit, factor * median(known), unit)


def finish(figure, title, note, file_name):
    """Title, legend, note under the chart, then save."""
    figure.suptitle(title, color=TEXT, fontsize=12, x=0.01, ha="left")
    handles, labels = figure.axes[0].get_legend_handles_labels()         # the series and their names
    figure.legend(handles, labels, frameon=False, fontsize=9, loc="upper left", bbox_to_anchor=(0.01, 0.95), ncol=3)
    note = note.replace("$", "\\$")         # matplotlib reads text between two $ as a formula: \$ is a plain $
    figure.text(0.01, 0.01, note, color=TEXT_2, fontsize=8)
    figure.tight_layout(rect=(0, 0.02 + 0.13 * 4.2 / figure.get_figheight() * 0.9, 1, 0.95))   # room for note and title
    figure.savefig(file_name, dpi=150, facecolor=SURFACE)
    plt.close(figure)


def draw_bars(panel, periods, strategy, index, percent, limits, name):
    """One row of bars: the strategy (left, called `name`) and the S&P (right) for every block or year."""
    style(panel)
    panel.axhline(0, color=TEXT_2, linewidth=0.8)            # the zero line
    factor = 100.0 if percent else 1.0
    for numbers, shift, colour, label in [(strategy, -0.2, BLUE, name),
                                          (index, 0.2, VIOLET, "S&P 500, dividends reinvested")]:
        places = []
        heights = []
        for place in range(len(numbers)):
            height = 0.0 if numbers[place] is None else factor * numbers[place]
            if not percent:                  # the Sharpe ratio: cut at +-10
                height = max(-SHARPE_LIMIT, min(SHARPE_LIMIT, height))
            places.append(place + shift)
            heights.append(height)
        panel.bar(places, heights, width=0.37, color=colour, label=label)
    ticks = []
    names = []
    for place in range(len(periods)):        # a tick at the first block that ends in a new year
        year = periods[place][1][:4]
        if place == 0 or periods[place - 1][1][:4] != year:
            ticks.append(place)
            names.append(year)
    panel.set_xticks(ticks)
    panel.set_xticklabels(names)
    panel.set_xlim(-0.7, len(periods) - 0.3)
    panel.set_ylim(limits)


def draw_lines(panel, days, lines, highest):
    """
    Lines over time from 0 (or the lowest value, if one is negative) to `highest`:
    lines = a list of (numbers, colour, label); None is left out.
    """
    style(panel)
    dates = []
    for day in days:
        dates.append(to_date(day))
    lowest = 0.0
    for numbers, colour, label in lines:
        for number in numbers:
            if number is not None and number < lowest:
                lowest = 1.05 * number       # a negative value (a short delta): show it too, with 5% room
        heights = []
        for number in numbers:
            heights.append(float("nan") if number is None else number)   # nan: an empty number, not drawn
        panel.plot(dates, heights, color=colour, linewidth=1.3, label=label)
    panel.set_ylim(lowest, highest)


def bar_limits(report, name):
    """The y-axis of one row of bars, the same in all four runs: lowest and highest bar with 5% room."""
    numbers = [0.0]
    for key in report:
        for series in ["strategy", "index"]:
            for number in report[key][name][series]:
                if number is not None:
                    numbers.append(number if "sharpe" not in name else max(-SHARPE_LIMIT, min(SHARPE_LIMIT, number)))
    factor = 1.0 if "sharpe" in name else 100.0              # returns are drawn in %
    room = 0.05 * (max(numbers) - min(numbers))
    return factor * (min(numbers) - room), factor * (max(numbers) + room)


def highest_of(report, names):
    """The top of a line chart, the same in all four runs: the highest value with 5% room."""
    top = 0.0
    for key in report:
        for name in names:
            for number in report[key][name]:
                if number is not None:
                    top = max(top, number)
    return 1.05 * top


def draw_run(report, period, fill, folder, look):
    """The five figures of one run, saved in `folder`. look = the names and notes of the strategy (see LOOK)."""
    run = report[(period, fill)]
    os.makedirs(folder, exist_ok=True)       # exist_ok=True: no error if the folder is there
    note = look["note"] + "fill: " + FILL_TEXT[fill] + ". The S&P 500 from $10M the same way."
    when = ", " + period + ", " + FILL_TEXT[fill]

    # figures 1 and 3: bars, 30-day blocks on top, calendar years below
    for number, name, title, unit in [(1, "return", "Return", "%"), (3, "sharpe", "Sharpe ratio", "")]:
        figure, panels = plt.subplots(2, 1, figsize=(12, 7.8), facecolor=SURFACE)
        for panel, kind, ranges in [(panels[0], "30", run["blocks"]), (panels[1], "year", run["years"])]:
            row = run[name + "_" + kind]
            draw_bars(panel, ranges, row["strategy"], row["index"], unit == "%",
                      bar_limits(report, name + "_" + kind), look["name"])
            text = "%d blocks of 30 calendar days" % len(ranges)
            if kind == "year":
                text = "%d calendar years (the last one to %s)" % (len(ranges), ranges[-1][1])
            panel.set_title(text, color=TEXT, fontsize=10, loc="left")
            panel.set_title(mean_text("Strategy", row["strategy"], unit) + "   |   " + mean_text("S&P", row["index"], unit),
                            color=TEXT_2, fontsize=9, loc="right")
            panel.set_ylabel(title + (" (%)" if unit == "%" else ""), color=TEXT_2, fontsize=9)
        more = ""
        if name == "sharpe":
            more = ("\nWhole period: strategy %.2f, S&P %.2f. A 30-day Sharpe ratio is uncertain by about +-3.5, one year by "
                    "about +-1. Bars are cut at +-10, the mean and median use the true values."
                    % (run["whole"]["sharpe"], run["whole_index"]["sharpe"]))
        finish(figure, title + " per 30 calendar days and per calendar year" + when, note + more,
               folder + ("1_return.png" if name == "return" else look["sharpe_file"]))

    # figure 2: the volatility as lines, the last 30 calendar days on top, the last 365 below
    figure, panels = plt.subplots(2, 1, figsize=(12, 7.8), facecolor=SURFACE, sharex=True)    # sharex: one date axis
    for panel, window in zip(panels, ["30", "365"]):
        mine, theirs = run["vol_" + window], run["vol_index_" + window]
        top = highest_of(report, ["vol_" + window, "vol_index_" + window])
        lines = []
        for numbers, colour, label in [(mine, BLUE, look["name"]), (theirs, VIOLET, "S&P 500, dividends reinvested")]:
            in_percent = []
            for one in numbers:
                in_percent.append(None if one is None else 100.0 * one)
            lines.append((in_percent, colour, label))
        draw_lines(panel, run["days"], lines, 100.0 * top)
        panel.set_title("last %s calendar days" % window, color=TEXT, fontsize=10, loc="left")
        panel.set_title(mean_text("Strategy", mine, "%") + "   |   " + mean_text("S&P", theirs, "%"),
                        color=TEXT_2, fontsize=9, loc="right")
        panel.set_ylabel("Volatility (% a year)", color=TEXT_2, fontsize=9)
    finish(figure, "Volatility over the last 30 and 365 calendar days" + when,
           note + "\nStandard deviation of the daily returns in the window * sqrt(252). Whole period: strategy %.2f%%, S&P %.2f%%."
           % (100 * run["whole"]["volatility"], 100 * run["whole_index"]["volatility"]), folder + "2_volatility.png")

    # figure 4: the delta
    figure, panel = plt.subplots(figsize=(12, 5.2), facecolor=SURFACE)
    draw_lines(panel, run["days"], [(run["delta"], BLUE, look["name"])], highest_of(report, ["delta"]))
    for level, dashes in look["levels"]:
        panel.axhline(level, color=TEXT_2, linewidth=0.8, linestyle=dashes)
    panel.set_ylabel("Portfolio delta", color=TEXT_2, fontsize=9)
    held = []                                # the days that end with a position
    for one in run["delta"]:
        if one != 0:
            held.append(one)
    finish(figure, "Portfolio delta at the end of each day" + when,
           look["note"] + "fill: " + FILL_TEXT[fill] + ". " + look["delta_note"] +
           "\nDays with a position: %d of %d. On these days: mean %.2f, median %.2f, highest %.2f."
           % (len(held), len(run["delta"]), average(held), median(held), max(held)), folder + "4_delta.png")

    # figure 5: the crash loss
    figure, panel = plt.subplots(figsize=(12, 5.2), facecolor=SURFACE)
    in_percent = []
    for one in run["crash"]:
        in_percent.append(100.0 * one)
    draw_lines(panel, run["days"], [(in_percent, BLUE, look["name"])], 100.0 * highest_of(report, ["crash"]))
    panel.set_ylabel("Crash loss (% of the value)", color=TEXT_2, fontsize=9)
    finish(figure, "Crash loss at the end of each day" + when,
           look["note"] + "fill: " + FILL_TEXT[fill] + ". Crash loss: " + look["crash_note"] +
           " Mean %.1f%%, median %.1f%%, highest %.1f%%." % (average(in_percent), median(in_percent), max(in_percent)),
           folder + "5_crash_loss.png")


# ---- step 4: the Excel file --------------------------------------------------------

def write_sheet(book, name, explanation, header, rows, formats):
    """
    One sheet: the explanation in row 1, the column names in row 3, the numbers below.
    formats: one Excel number format per column, e.g. "0.00%" (a fraction shown in %).
    """
    sheet = book.create_sheet(name)
    sheet["A1"] = explanation
    sheet["A1"].font = Font(italic=True, color="52514E")
    for column in range(len(header)):        # Excel counts rows and columns from 1
        cell = sheet.cell(row=3, column=column + 1, value=header[column])
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E79")                # a dark blue background
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        sheet.column_dimensions[get_column_letter(column + 1)].width = 17
    sheet.row_dimensions[3].height = 32
    for line in range(len(rows)):
        for column in range(len(header)):
            cell = sheet.cell(row=line + 4, column=column + 1, value=rows[line][column])
            cell.number_format = formats[column]
    sheet.freeze_panes = "A4"                # the first three rows stay visible when scrolling
    return sheet


def write_excel(report, file_name=EXCEL_FILE, strategy="Alprime Strategy",
                crash_text="The most the position could still lose in a crash, in % of the value (figure 5). 0: no position."):
    """
    All numbers of the figures, one sheet per figure and kind of period, both periods below each other.
    file_name, strategy, crash_text: the file, the name in the summary and the text of the crash sheet. What stands
    behind = is used when nothing is given (the Alprime Strategy). "Backtests/shared/excel_files.py" gives them for
    the other strategies.
    """
    book = Workbook()
    book.remove(book.active)                 # openpyxl starts with one empty sheet: not needed
    names = ["Strategy, mid", "Strategy, f = 0.25", "S&P 500 with dividends"]

    # the summary
    rows = []
    lines = [("Value at the end ($, from $10M)", "end", "#,##0"), ("Growth per year", "growth", "0.00%"),
             ("Volatility per year", "volatility", "0.00%"), ("Sharpe ratio", "sharpe", "0.00"),
             ("Largest fall", "fall", "0.00%")]
    summary_formats = []
    for period in PERIODS:
        mid, f025 = report[(period, "mid")], report[(period, "f025")]
        for text, key, number_format in lines:
            rows.append([period, text, mid["whole"][key], f025["whole"][key], mid["whole_index"][key]])
            summary_formats.append(number_format)
        for text, key, number_format in [("Mean return of 30 calendar days", "return_30", "0.00%"),
                                         ("Mean return of a calendar year", "return_year", "0.00%")]:
            rows.append([period, text, average(mid[key]["strategy"]), average(f025[key]["strategy"]), average(mid[key]["index"])])
            summary_formats.append(number_format)
        for text, key, number_format in [("Average delta (days without a position count as 0)", "delta", "0.00"),
                                         ("Average crash loss", "crash", "0.0%")]:
            rows.append([period, text, average(mid[key]), average(f025[key]), None])
            summary_formats.append(number_format)
        rows.append([period, "Highest crash loss", max(mid["crash"]), max(f025["crash"]), None])
        summary_formats.append("0.0%")
    sheet = write_sheet(book, "Summary", strategy + ", whole period, P&L reinvested from $10M. Growth: compounded, a year = 252 "
                        "trading days. 2020-2026 ends on 14 August 2026.", ["Period", "Measure"] + names, rows, ["@"] * 5)
    sheet.column_dimensions["B"].width = 48
    for line in range(len(rows)):            # in this sheet every row has its own number format
        for column in [3, 4, 5]:
            sheet.cell(row=line + 4, column=column).number_format = summary_formats[line]

    # return and Sharpe ratio, per 30 calendar days and per calendar year
    for name, kind, title, explanation, number_format in [
            ("return", "30", "Return 30 days", "Return of each block of 30 calendar days (figure 1, top).", "0.00%"),
            ("return", "year", "Return years", "Return of each calendar year (figure 1, bottom). 2026 ends on 14 August.", "0.00%"),
            ("sharpe", "30", "Sharpe 30 days", "Sharpe ratio of each block of 30 calendar days, per year (figure 3, top; there cut at +-10).", "0.00"),
            ("sharpe", "year", "Sharpe years", "Sharpe ratio of each calendar year (figure 3, bottom). 2026 ends on 14 August.", "0.00")]:
        rows = []
        for period in PERIODS:
            mid, f025 = report[(period, "mid")], report[(period, "f025")]
            ranges = mid["blocks"] if kind == "30" else mid["years"]
            key = name + "_" + kind
            for place in range(len(ranges)):
                rows.append([to_date(ranges[place][0]), to_date(ranges[place][1]), mid[key]["strategy"][place],
                             f025[key]["strategy"][place], mid[key]["index"][place]])
        write_sheet(book, title, explanation, ["First trading day", "Last trading day"] + names, rows,
                    ["yyyy-mm-dd", "yyyy-mm-dd"] + [number_format] * 3)

    # volatility, delta and crash loss, per day
    rows_vol, rows_delta, rows_crash = [], [], []
    for period in PERIODS:
        mid, f025 = report[(period, "mid")], report[(period, "f025")]
        for place in range(len(mid["days"])):
            day = to_date(mid["days"][place])
            rows_vol.append([day, mid["vol_30"][place], f025["vol_30"][place], mid["vol_index_30"][place],
                             mid["vol_365"][place], f025["vol_365"][place], mid["vol_index_365"][place]])
            rows_delta.append([day, mid["delta"][place], f025["delta"][place]])
            rows_crash.append([day, mid["crash"][place], f025["crash"][place]])
    write_sheet(book, "Volatility", "Volatility per year over the last 30 and the last 365 calendar days (figure 2). Empty: the window is "
                "not complete yet.", ["Day"] + ["30 days: " + one for one in names] + ["365 days: " + one for one in names],
                rows_vol, ["yyyy-mm-dd"] + ["0.00%"] * 6)
    write_sheet(book, "Delta", "Portfolio delta at the end of each day (figure 4). 0: no position.", ["Day"] + names[:2],
                rows_delta, ["yyyy-mm-dd", "0.000", "0.000"])
    write_sheet(book, "Crash loss", crash_text,
                ["Day"] + names[:2], rows_crash, ["yyyy-mm-dd", "0.0%", "0.0%"])
    book.save(file_name)
    print("written:", file_name)


# ---- main -------------------------------------------------------------------------

def whole_period(series):
    """End value, growth a year, volatility, Sharpe ratio and largest fall of the whole period."""
    years = len(series["returns"]) / DAYS_PER_YEAR
    return {"end": series["values"][-1],     # [-1]: the last day
            "growth": (series["values"][-1] / START_VALUE) ** (1.0 / years) - 1.0,
            "volatility": volatility_of(series["returns"]),
            "sharpe": sharpe_of(series["returns"], series["bills"]),
            "fall": largest_fall(series["values"])}


def main():
    spot = read_spot()
    report = {}                              # (period, fill) -> every number of its figures
    for period in PERIODS:
        for fill in FILLS:
            print(period, fill)
            run = read_run(period, fill)
            index = read_index(run["days"], run["bills"])
            for kind, ranges in [("30", block_ranges(run["days"])), ("year", year_ranges(run["days"]))]:
                mine = period_measures(run, ranges)          # (returns, Sharpe ratios)
                theirs = period_measures(index, ranges)
                run["return_" + kind] = {"strategy": mine[0], "index": theirs[0]}
                run["sharpe_" + kind] = {"strategy": mine[1], "index": theirs[1]}
                named = []                   # the ranges with dates instead of list positions
                for first, last in ranges:
                    named.append((run["days"][first], run["days"][last]))
                run["blocks" if kind == "30" else "years"] = named
            for window in [30, 365]:
                run["vol_%d" % window] = rolling_volatility(run, window)
                run["vol_index_%d" % window] = rolling_volatility(index, window)
            run["whole"] = whole_period(run)
            run["whole_index"] = whole_period(index)
            run["delta"] = daily_delta(period, fill, run, spot)
            report[(period, fill)] = run
            w, i = run["whole"], run["whole_index"]
            print("   strategy: end %.2f M$, growth %.2f%%, volatility %.2f%%, Sharpe %.2f, largest fall %.1f%%"
                  % (w["end"] / 1e6, 100 * w["growth"], 100 * w["volatility"], w["sharpe"], 100 * w["fall"]))
            print("   S&P 500:  end %.2f M$, growth %.2f%%, volatility %.2f%%, Sharpe %.2f, largest fall %.1f%%"
                  % (i["end"] / 1e6, 100 * i["growth"], 100 * i["volatility"], i["sharpe"], 100 * i["fall"]))
            print("   30 days: mean %.2f%%, years: mean %.2f%%, crash loss average %.1f%%, highest %.1f%%"
                  % (100 * average(run["return_30"]["strategy"]), 100 * average(run["return_year"]["strategy"]),
                     100 * average(run["crash"]), 100 * max(run["crash"])))
    for period in PERIODS:
        for fill in FILLS:
            folder = FIGURES + fill + "/" + period + "/"
            draw_run(report, period, fill, folder, LOOK)
            print("figures written:", folder)
    write_excel(report)


# run main() only when this file is started itself, not when another script imports its functions
if __name__ == "__main__":
    main()
