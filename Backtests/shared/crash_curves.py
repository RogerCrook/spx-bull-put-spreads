"""
CRASH CURVES, step 2: figure 6 of every strategy, one comparison chart and an Excel file (2026-12-17)

What this file is for:
    It draws the numbers of crash_curves_collect.py (step 1, the calculation is explained there): what a strategy
    loses, in % of its value, if the S&P 500 suddenly falls by 0 to 100% and stays there until the options expire.

How to read figure 6:
    across  : how far the S&P 500 falls
    down    : the change of the strategy's value
    The position is different every day, so the curve was worked out for every day: the thick line is the mean of all
    days, the dotted line the median, the light area holds 9 of 10 days, and the dashed line is the worst day for
    each fall (it can be another day for every fall). Purple: the S&P 500 itself.

Reads:  Backtests/Comparison/work/crash_curves.csv
Writes: 6_crash_curve.png into the figure folder of every strategy, fill and period,
        Backtests/Comparison/figures/<period>_<fill>.png (the main strategies in one chart) and
        Backtests/Comparison/Crash_curves.xlsx (the numbers)

Run it from the main folder (Masterarbeit):
    python "Backtests/shared/crash_curves.py"
"""

import os                                    # os.makedirs: makes the folder for the comparison

import matplotlib.pyplot as plt              # the charts
from openpyxl import Workbook                # writes the Excel file

import alprime_report as report              # our colours, the quiet axes, the title and note, the Excel sheet

# ---- settings ---------------------------------------------------------------------

CURVES = "Backtests/Comparison/work/crash_curves.csv"
COMPARE_FOLDER = "Backtests/Comparison/figures/"
EXCEL_FILE = "Backtests/Comparison/Crash_curves.xlsx"
LADDER = "Backtests/Ladder/figures/"
LOWEST, HIGHEST = -60.0, 18.0                # the y-axis in %, the same in every figure, so they can be compared
HIGHEST_HEDGED = 100.0                       # only for Hedged, whose many bought puts gain several times that in a deep crash

# strategy -> (its name in the figures, the folder of its figures; {fill} and {period} are filled in)
FOLDERS = {
    "Alprime Strategy": ("Alprime Strategy", "Backtests/Alprime_Strategy/figures/maximum_checks/{fill}/{period}/"),
    "Later exit": ("Later exit", "Backtests/Later_exit/figures/Original/{fill}/{period}/"),
    "Research": ("Research", "Backtests/Later_exit/figures/Research/{fill}/{period}/"),
    "Hedged": ("Hedged", "Backtests/Long_vega/figures/{fill}/{period}/"),
    "Joint vega": ("Joint vega", "Backtests/Joint_vega/figures/{fill}/{period}/"),
    "2B": ("Ladder 2B", LADDER + "2B/{fill}/{period}/"),
    "LearnCool": ("LearnCool", LADDER + "LearnCool/{fill}/{period}/"),
    "Budget30": ("Ladder 30%", LADDER + "Budget30/{fill}/{period}/"),
    "Budget35": ("Ladder 35%", LADDER + "Budget35/{fill}/{period}/"),
    "Budget40": ("Ladder 40%", LADDER + "Budget40/{fill}/{period}/"),
    "Reserve30": ("Reserve 30%", LADDER + "Reserve30/{fill}/{period}/"),
    "Reserve35": ("Reserve 35%", LADDER + "Reserve35/{fill}/{period}/"),
    "Reserve40": ("Reserve 40%", LADDER + "Reserve40/{fill}/{period}/"),
    "Balanced30": ("Balanced 30%", LADDER + "Balanced30/{fill}/{period}/"),
    "Balanced35": ("Balanced 35%", LADDER + "Balanced35/{fill}/{period}/"),
    "Balanced40": ("Balanced 40%", LADDER + "Balanced40/{fill}/{period}/"),
}
# the strategies in the comparison chart and their colours (a choice: one of each kind)
COMPARED = [("Alprime Strategy", report.BLUE), ("Later exit", "#1b7f5c"), ("Joint vega", "#d08a00"),
            ("Reserve35", "#8a8983"), ("2B", "#c2452d")]
NOTE = ("The S&P 500 falls at once, before anything can be traded, and stays there until the options expire. "
        "For the position at the end of every day.\n")


def read_curves():
    """The curves: (strategy, period, fill) -> {"mean": [101 numbers], "median": [...], ...}."""
    curves = {}
    for row in report.read_rows(CURVES):
        key = (row["strategy"], row["period"], row["fill"])
        if key not in curves:
            curves[key] = {"mean": [], "median": [], "low5": [], "high95": [], "worst": []}
        for name in curves[key]:
            curves[key][name].append(float(row[name]))       # the rows are in the order of the falls 0, 1, ..., 100
    return curves


def style(panel):
    """The axes of a crash curve: our quiet axes, 0 to 100% across, the zero line and the S&P 500 itself."""
    report.style(panel)
    panel.axhline(0, color=report.TEXT_2, linewidth=0.8)
    panel.set_xlim(0, 100)
    panel.set_ylim(LOWEST, HIGHEST)
    panel.set_xlabel("The S&P 500 suddenly falls by (%)", color=report.TEXT_2, fontsize=9)


def index_line():
    """The S&P 500 itself: 0, -1, ..., -100."""
    line = []
    for fall in range(0, 101):
        line.append(-fall)
    return line


def draw_figure(name, curve, period, fill, file_name):
    """Figure 6 of one strategy."""
    falls = list(range(0, 101))
    figure, panel = plt.subplots(figsize=(12, 6.2), facecolor=report.SURFACE)
    style(panel)
    # fill_between: the area between two lines; alpha: how see-through it is
    panel.fill_between(falls, curve["low5"], curve["high95"], color=report.BLUE, alpha=0.20, linewidth=0, label="9 of 10 days")
    panel.plot(falls, curve["mean"], color=report.BLUE, linewidth=2.2, label=name + ", mean")
    panel.plot(falls, curve["median"], color=report.BLUE, linewidth=1.4, linestyle=":", label="median")
    panel.plot(falls, curve["worst"], color=report.TEXT, linewidth=1.1, linestyle="--", label="worst day")
    panel.plot(falls, index_line(), color=report.VIOLET, linewidth=1.5, label="S&P 500 itself")
    cut = ""
    if name == "Hedged":
        panel.set_ylim(LOWEST, HIGHEST_HEDGED)               # another scale than the other figures
        cut = " Gains above 100% are cut off, and the scale differs from the other strategies."
    panel.set_ylabel("Change of the strategy's value (%)", color=report.TEXT_2, fontsize=9)
    parts = []                               # a few points of the curve in words
    for fall in [10, 20, 30, 50]:
        parts.append("-%d%%: %.1f / %.1f%%" % (fall, curve["mean"][fall], curve["worst"][fall]))
    note = NOTE + "Mean / worst day if the S&P falls by   " + "   |   ".join(parts) + "\nThe worst day can be another day for every fall." + cut
    report.finish(figure, "Crash curve: what a sudden fall of the S&P 500 would cost, " + period + ", " + report.FILL_TEXT[fill],
                  note, file_name)


def draw_comparison(curves, period, fill):
    """The main strategies in one chart: the mean on the left, the worst day on the right."""
    figure, panels = plt.subplots(1, 2, figsize=(13, 6.4), facecolor=report.SURFACE, sharey=True)   # sharey: one y-axis
    for panel, measure, title in [(panels[0], "mean", "Mean of all days"), (panels[1], "worst", "Worst day")]:
        style(panel)
        for strategy, colour in COMPARED:
            panel.plot(range(0, 101), curves[(strategy, period, fill)][measure], color=colour, linewidth=2.0,
                       label=FOLDERS[strategy][0])
        panel.plot(range(0, 101), index_line(), color=report.VIOLET, linewidth=1.5, label="S&P 500 itself")
        panel.set_title(title, color=report.TEXT, fontsize=10, loc="left")
    panels[0].set_ylabel("Change of the strategy's value (%)", color=report.TEXT_2, fontsize=9)
    figure_note = NOTE + "The worst day can be another day for every fall."
    handles, labels = panels[0].get_legend_handles_labels()
    figure.suptitle("Crash curves of the main strategies, " + period + ", " + report.FILL_TEXT[fill], color=report.TEXT,
                    fontsize=12, x=0.01, ha="left")
    figure.legend(handles, labels, frameon=False, fontsize=9, loc="upper left", bbox_to_anchor=(0.01, 0.95), ncol=6)
    figure.text(0.01, 0.01, figure_note, color=report.TEXT_2, fontsize=8)
    figure.tight_layout(rect=(0, 0.06, 1, 0.92))             # room for the title, the legend and the note
    figure.savefig(COMPARE_FOLDER + period + "_" + fill + ".png", dpi=150, facecolor=report.SURFACE)
    plt.close(figure)


def write_excel(curves):
    """One sheet with the mean and one with the worst day of all strategies, per period and fill, and one with everything."""
    book = Workbook()
    book.remove(book.active)                 # openpyxl starts with one empty sheet: not needed
    for measure, title in [("mean", "Mean"), ("worst", "Worst day")]:
        for period in report.PERIODS:
            for fill in report.FILLS:
                header = ["S&P 500 falls by"]
                for strategy in FOLDERS:
                    header.append(FOLDERS[strategy][0])
                rows = []
                for fall in range(0, 101):
                    row = [fall / 100.0]     # a fraction, shown by Excel in %
                    for strategy in FOLDERS:
                        row.append(curves[(strategy, period, fill)][measure][fall] / 100.0)
                    rows.append(row)
                report.write_sheet(book, title + " " + period + " " + fill,
                                   title + ": change of the strategy's value if the S&P 500 suddenly falls, " + period + ", " +
                                   report.FILL_TEXT[fill] + ".", header, rows, ["0%"] + ["0.0%"] * len(FOLDERS))
    rows = []
    for strategy, period, fill in curves:
        for fall in range(0, 101):
            row = [FOLDERS[strategy][0], period, report.FILL_TEXT[fill], fall / 100.0]
            for measure in ["mean", "median", "low5", "high95", "worst"]:
                row.append(curves[(strategy, period, fill)][measure][fall] / 100.0)
            rows.append(row)
    report.write_sheet(book, "All numbers", "Everything in figure 6. 9 of 10 days lie between the 5% and the 95% point.",
                       ["Strategy", "Period", "Fill", "S&P 500 falls by", "Mean", "Median", "5% point", "95% point", "Worst day"],
                       rows, ["@", "@", "@", "0%"] + ["0.0%"] * 5)
    book.save(EXCEL_FILE)


def main():
    curves = read_curves()
    os.makedirs(COMPARE_FOLDER, exist_ok=True)
    for strategy, period, fill in curves:
        name, folder = FOLDERS[strategy]
        path = folder.replace("{fill}", fill).replace("{period}", period)
        draw_figure(name, curves[(strategy, period, fill)], period, fill, path + "6_crash_curve.png")
    print("figures 6 written:", len(curves))
    for period in report.PERIODS:
        for fill in report.FILLS:
            draw_comparison(curves, period, fill)
    print("comparison charts in", COMPARE_FOLDER)
    write_excel(curves)
    print("written:", EXCEL_FILE)


if __name__ == "__main__":
    main()
