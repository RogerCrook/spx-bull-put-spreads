"""Follow up on SPX month-ends, 2004 and tick sizes. Read-only, no backtest.

Run python -B checks/check_spx_flags.py from the project folder.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from datetime import date

from check_spx_archives import CAL, REPEATS, cobweb, index_value, monthlies, rates
from check_spx_books import CBOE, COB, DX, EPS, GROUP, KEY, in_window, read_month

LOCAL = Path("C:/Dokumente/Masterarbeit_local/test_2003-2011")
# The calendar includes missing vendor dates. Do not substitute the last available day.
DATES = list(CAL.index)
ENDS = set(CAL.groupby(CAL.index.str[:7]).apply(lambda x: x.index.max()))
# These are the eight largest Cobweb VIX differences. They are a diagnostic
# selected AFTER the VIX comparison. Do not treat them as independent evidence.
LARGE = set("2004-08-16 2004-08-11 2004-08-09 2004-08-10 2004-08-05 2004-08-04 2004-07-28 2004-11-19".split())
# Two ordinary sessions, a policy announcement day and the last session of the year.
DAYS = ["2012-01-03", "2012-06-01", "2012-09-13", "2012-12-31"]


def compare_widths(cob):
    # Match each month's last session to its neighbours by the same contract.
    # Requiring all three dates avoids changes in composition and days to expiry.
    day = cob.quote_datetime.str[:10]
    w = cob.ask - cob.bid
    by_day = {}
    for d, group in cob.groupby(day):
        by_day[d] = group.set_index(["root", "expiration", "strike"])
    results = []
    for d in sorted(ENDS):
        i = DATES.index(d)
        if i + 1 == len(DATES):
            continue
        block = DATES[i - 1:i + 2]
        if not all(x in by_day for x in block):
            continue
        widths = []
        for x in block:
            q = by_day[x]
            widths.append(q.ask - q.bid)
        # Join by contract in columns, retaining only keys on all three days.
        t = pd.concat(widths, axis=1, join="inner")
        if len(t):
            t.columns = ["before", "end", "after"]
            baseline = (t.before.sum() + t.after.sum()) / 2
            results.append([d, len(t), t.end.sum(), baseline])
    r = pd.DataFrame(results, columns=["day", "n", "total", "baseline"])
    print("Cobweb year | month-ends with both neighbours, matched triples, narrower dates, width change %")
    for year, g in r.groupby(r.day.str[:4]):
        print(year, len(g), g.n.sum(), (g.total < g.baseline).sum(),
              round(100 * (g.total.sum() / g.baseline.sum() - 1), 2))
    old = r.loc[r.day < "2012"]
    print("2003-11", len(old), old.n.sum(), (old.total < old.baseline).sum(),
          round(100 * (old.total.sum() / old.baseline.sum() - 1), 2))
    print("all Cobweb off .05 grid", off_grid(cob).sum(), len(w))


def off_grid(p):
    # 20 ticks of 0.05 per point. A noninteger multiple is off the five-cent grid.
    # This is a permissive diagnostic even where the tick is 0.10.
    bid = p.bid * 20
    ask = p.ask * 20
    return ((bid - bid.round()).abs() > EPS) | ((ask - ask.round()).abs() > EPS)


def matched(a, b, label):
    m = a.merge(b, on=KEY, suffixes=("_a", "_b"), validate="one_to_one")
    db = (m.bid_a - m.bid_b).abs()
    da = (m.ask_a - m.ask_b).abs()
    largest = np.maximum(db, da)  # for each quote take the larger side error
    mid = ((m.bid_a + m.ask_a - m.bid_b - m.ask_b) / 2).abs()
    dw = (m.ask_a - m.bid_a) - (m.ask_b - m.bid_b)
    # Use a preassigned list of sessions. The statistic counts matching contracts,
    # not the number of distinct strikes or trading opportunities.
    print(label, "pairs, exact, both within .01, mid within .10, width within .10, total width change %")
    for d in ["all"] + DAYS:
        mask = m.quote_datetime.str.startswith(d if d != "all" else "2012")
        print(d, mask.sum(), (largest[mask] < EPS).sum(), (largest[mask] <= .01 + EPS).sum(),
              (mid[mask] <= .10 + EPS).sum(), (dw[mask].abs() <= .10 + EPS).sum(),
              round(100 * dw[mask].sum() / (m.ask_b[mask] - m.bid_b[mask]).sum(), 2))
    if label == "Cobweb":
        for root, t in m.groupby("root"):
            e = t.loc[t.quote_datetime.str[:10].isin(ENDS)]
            if len(e):
                print(root, "month-end pairs", len(e), "total width change %",
                      round(100 * dw.loc[e.index].sum() / (e.ask_b - e.bid_b).sum(), 2))


def failed_keys(p):
    """Get the contracts in any 2004 violation, including the neighbouring legs."""
    q = p.sort_values(KEY).reset_index(drop=True)   # number the sorted rows consecutively
    groups = q.groupby(GROUP)[["bid", "ask", "strike"]]
    x = groups.shift(1)
    y = groups.shift(2)
    gap = q.strike - x.strike
    w = gap / (q.strike - y.strike)
    inside = (q.strike / q.spot).between(.75, 1.0)
    vertical = (x.bid > q.ask + EPS) | (q.bid - x.ask > gap + EPS)
    convex = x.bid > w * y.ask + (1 - w) * q.ask + EPS
    bad = inside & (vertical | convex)
    dates = q.quote_datetime.str[:10]
    print("2004 flags, dates, flags on 8 large VIX gaps, overlapping dates",
          bad.sum(), dates[bad].nunique(), (bad & dates.isin(LARGE)).sum(),
          len(set(dates[bad]) & LARGE))
    # Shift back to flag the neighbouring contracts in the failed comparisons.
    touched = bad | bad.shift(-1, fill_value=False) | (convex & inside).shift(-2, fill_value=False)
    keys = set()
    for row in q.loc[touched].itertuples():
        keys.add((row.quote_datetime[:10], row.root, row.expiration, row.strike))
    return keys


def investigate_calls():
    """Test a possible explanation of the eight largest 2004 VIX gaps.

    Use the same rule on ALL available dates in 2004. Remove from a temporary
    copy the whole strike with the higher call bid in a crossed vertical.
    This is a sensitivity check. Either side of a crossed pair could be wrong.
    """
    curve = rates()
    calendar = monthlies()
    data = pd.read_csv("Data/08_vix/VIX_History.csv")
    data.index = pd.to_datetime(data.DATE, format="%m/%d/%Y").dt.strftime("%Y-%m-%d")
    samples = []
    for day in CAL.index:
        if day[:4] != "2004" or day in REPEATS:
            continue
        rows = cobweb(day)
        hour = int(CAL.at[day, "end"][:2]) + .25
        base = index_value(day, rows, calendar, hour, curve.loc[day])
        if base is None:
            continue
        spot = CAL.at[day, "Close"]
        today = date.fromisoformat(day)
        labels = [label for label, end in calendar if (end - today).days >= 7]
        flagged = set()
        above = 0
        for label in labels[:2]:
            # Sort within one expiry. Compare only successive strikes in this raw file.
            chain = sorted(row[1:] for row in rows if row[0] == label)
            for i in range(1, len(chain)):
                k, bid, ask, _, _ = chain[i]
                lower, b, a, _, _ = chain[i - 1]
                if k > spot and 0 <= b < a and a + EPS < bid < ask:
                    flagged.add((label, k))
                    above += int(lower > 1.03 * spot)  # both calls above the cleaning cutoff
        test = [row for row in rows if row[:2] not in flagged]
        after = index_value(day, test, calendar, hour, curve.loc[day])
        assert after is not None
        official = data.at[day, "CLOSE"]
        samples.append([day in LARGE, len(flagged), above, abs(base - official), abs(after - official)])
    frame = pd.DataFrame(samples, columns=["large", "flags", "outside", "base", "test"])
    print("2004 large gap group, dates, affected dates, pairs, both above cutoff, median before/after, remaining >2")
    for large, f in frame.groupby("large"):
        print(large, len(f), (f["flags"] > 0).sum(), f["flags"].sum(), f.outside.sum(),
              round(f.base.median(), 4), round(f.test.median(), 4), (f.test > 2).sum())


def exposure(keys):
    """Only count dates and contract overlaps. Never estimate hypothetical P&L."""
    directory = LOCAL / "alprime/runs"
    suffix = "_cobweb_2003-2011_f025.csv"
    equity = pd.read_csv(directory / ("equity" + suffix), index_col="date")
    t = pd.read_csv(directory / ("trades" + suffix),
                    usecols=["entry_time", "exit_time", "root", "expiration", "strike_short", "strike_long"])
    held = pd.read_csv(directory / ("positions" + suffix),
                       usecols=["date", "root", "expiration", "strike_short", "strike_long"])
    opens = equity.count_positions_opened
    closes = t.exit_time.str[:10]
    print("Alprime totals", opens.sum(), len(closes))
    for label, dates in [("month-ends", ENDS), ("8 large VIX gaps", LARGE)]:
        print("Alprime", label, "entries, exits, end-of-day invested dates",
              opens[opens.index.isin(dates)].sum(), closes.isin(dates).sum(),
              held.loc[held.date.isin(dates), "date"].nunique())
    # Count actual events by subperiod and contract family, without copying any prices.
    for first, last in [("2003", "2008"), ("2008", "2009"), ("2009", "2012")]:
        dates = {d for d in ENDS if first <= d < last}
        exits = t.loc[closes.isin(dates)]
        print("Alprime month-ends", first, "until", last, "exclusive, opens/exits/SPX exits",
              opens[opens.index.isin(dates)].sum(), len(exits), (exits.root == "SPX").sum())
    # Include the last open position at entry via the end-of-day position file.
    for label, data, field in [("end-of-day", held, "date"), ("exits", t, "exit_time")]:
        hits = 0
        for row in data.itertuples():
            d = getattr(row, field)[:10]    # select the named date field of this row
            for k in [row.strike_short, row.strike_long]:
                hits += int((d, row.root, row.expiration, k) in keys)
        print("Alprime", label, "legs in 2004 failed tests", hits)
    path = LOCAL / "trendband/test/TrendBand_fewer_checks_20261221/trial_2012/cobweb/daily_out.csv"
    history = pd.read_csv(path, usecols=["day", "path", "account", "entries", "closed", "cuts"])
    # Paths 25 through 49 are the 25 timings at f=0.25 in evaluate_test.py.
    for account, name in enumerate(["Budget", "Balanced", "TrendBand"]):
        table = history.loc[(history.account == account) & (history.path >= 25)]
        assert table.path.nunique() == 25
        counters = ["entries", "closed", "cuts"]
        table = table.sort_values(["path", "day"])
        # Convert cumulative counters into daily increments separately for each timing.
        changes = table.groupby("path")[counters].diff().fillna(table[counters])
        assert (changes >= 0).all().all()
        dates = pd.to_datetime(table.day, format="%Y%m%d").dt.strftime("%Y-%m-%d")
        for label, mask in [("all", dates.notna()), ("month-ends", dates.isin(ENDS)),
                            ("8 large VIX gaps", dates.isin(LARGE))]:
            # Keep all timings, including those with zero events in a subset.
            by_path = changes.loc[mask].groupby(table.path).sum()
            print(name, label, "median opens/closes/cuts", by_path.median().tolist(),
                  "totals", by_path.sum().tolist())


def main():
    all_cob, all_dx, all_ref, final, old = [], [], [], [], []
    for month in sorted(set(CAL.index.str[:7])):
        book = read_month(COB / "clean", month)
        p = book.loc[book.option_type == "P"]
        all_cob.append(in_window(p))
        if month.startswith("2004"):
            old.append(p)
        if month < "2010":
            continue
        for folder, collection in [(DX / "clean", all_dx), (CBOE, all_ref)]:
            if folder == CBOE and month < "2012":
                continue
            book = read_month(folder, month)
            p = in_window(book.loc[book.option_type == "P"])
            clock = p.quote_datetime.str[11:16]
            end = p.quote_datetime.str[:10].map(CAL.end)
            close = end.str[:2] + ":00"
            shared = (clock > "09:30") & (clock < close) & clock.str[3:].isin(["00", "30"])
            collection.append(p.loc[shared])
            if folder == CBOE:
                final.append(p.loc[clock == end])
    # Join months vertically with a new, unique row number.
    cob = pd.concat(all_cob, ignore_index=True)
    dx = pd.concat(all_dx, ignore_index=True)
    ref = pd.concat(all_ref, ignore_index=True)
    compare_widths(cob)
    for label, table in [("DX", dx), ("Cboe", ref)]:
        for year, group in table.groupby(table.quote_datetime.str[:4]):
            print(label, year, "off .05 grid", off_grid(group).sum(), len(group))
    matched(dx.loc[dx.quote_datetime.str.startswith("2012")], ref, "DX")
    matched(cob.loc[cob.quote_datetime.str.startswith("2012")], pd.concat(final), "Cobweb")
    # The earlier exposure study requires private logs from a different strategy.
    if (LOCAL / "trendband/test/TrendBand_fewer_checks_20261221/trial_2012/cobweb/daily_out.csv").is_file():
        exposure(failed_keys(pd.concat(old)))
    investigate_calls()


if __name__ == "__main__":
    main()
