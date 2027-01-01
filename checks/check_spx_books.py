"""Read-only checks of SPX quotes, 2003-12. Run from the project root.

python -B checks/check_spx_books.py
Only totals and differences are printed. No option records are saved.
The quote window is the one in check_put_rules.py. It is a rough proxy,
not a reconstruction of the contracts held by any account.
"""
from pathlib import Path
from collections import defaultdict

import numpy as np
import pandas as pd

COB = Path("Data/12_cobweb")
DX = Path("Data/11_optionsdx")
CBOE = Path("Data/02_clean")
GROUP = ["quote_datetime", "root", "expiration"]
KEY = GROUP + ["strike"]
EPS = 1e-8       # Leave room for floating point arithmetic, in index points.


def rates():
    """The same public Treasury series as in the project, including its early extension."""
    old = pd.read_csv(COB / "method/rates_before_project.csv", index_col="observation_date")
    curve = {}
    for code, days in [("DGS1MO", 30), ("DGS3MO", 91), ("DGS6MO", 182)]:
        # Use the date as row label and interpret a dot as missing.
        new = pd.read_csv("Data/03_treasury_bills/" + code + ".csv",
                          index_col="observation_date", na_values=".")
        # Join the two periods vertically. Use only rates known by that day.
        r = pd.concat([old[code], new[code]]).sort_index().ffill() / 100
        assert r.index.is_unique
        tau = days / 365
        curve[days] = np.log1p(r * tau) / tau    # log1p(x) means log(1+x).
    # Include all trading sessions. A bond holiday takes the preceding value.
    dates = pd.read_csv(COB / "method/sessions.csv")["Date"]
    return pd.DataFrame(curve).reindex(dates, method="ffill")


def read_month(folder, month):
    # usecols reads only the fields needed for these checks.
    cols = KEY + ["option_type", "bid", "ask", "dte", "spot"]
    book = pd.read_csv(folder / ("spx_" + month + ".csv"), usecols=cols)
    # between includes both endpoints. Keep all strikes for the neighbour tests.
    return book.loc[book.dte.between(25, 95)].copy()


def put_tests(p, label, counts):
    # Sort so that the two preceding rows in the same group are the lower strikes.
    p = p.sort_values(KEY)
    neighbours = p.groupby(GROUP, sort=False)[["strike", "bid", "ask"]]
    one = neighbours.shift(1)     # For the lowest strike this gives empty values.
    two = neighbours.shift(2)
    gap = p.strike - one.strike
    assert (gap.dropna() > 0).all()
    # Compare the bid received for a sale with the ask paid for a purchase.
    order = one.bid > p.ask + EPS
    slope = p.bid - one.ask > gap + EPS
    weight = gap / (p.strike - two.strike)
    butterfly = one.bid > weight * two.ask + (1 - weight) * p.ask + EPS
    # As in check_put_rules.py, count once at the highest strike of each test.
    # | means 'or' row by row. Missing neighbours cannot trigger a test.
    bad = order | slope | butterfly
    inside = (p.strike / p.spot).between(0.75, 1.00)
    # & means both conditions must hold for that row. A sum counts True values.
    counts[label] += [inside.sum(), (inside & bad).sum(), (inside & order).sum(),
                      (inside & slope).sum(), (inside & butterfly).sum()]


def parity(book, p, curve, label, counts):
    # One call and one put per contract key. Suffixes distinguish the two prices.
    c = book.loc[book.option_type == "C", KEY + ["bid", "ask"]]
    pairs = p.merge(c, on=KEY, suffixes=("_p", "_c"), validate="one_to_one")
    # .str[:10] keeps the date. map looks up the rate for each observation.
    day = pairs.quote_datetime.str[:10]
    days = pairs.dte
    short = day.map(curve[30])
    medium = day.map(curve[91])
    long = day.map(curve[182])
    # Linear interpolation. clip confines each weight to its own interval.
    r = short + (medium - short) * ((days - 30) / 61).clip(0, 1)
    r += (long - medium) * ((days - 91) / 91).clip(0, 1)
    assert r.notna().all()
    pv = pairs.strike * np.exp(-r * days / 365)
    # At each strike parity gives an interval for D*F. Test for one point
    # that all intervals share. No fitted or vendor forward is used here.
    pairs["lo"] = pv + pairs.bid_c - pairs.ask_p
    pairs["hi"] = pv + pairs.ask_c - pairs.bid_p
    slices = pairs.groupby(GROUP, sort=False)
    gap = slices.lo.max() - slices.hi.min()
    gap = gap.loc[slices.size() >= 3]  # at least three paired strikes
    counts[label] += [len(gap), (gap > EPS).sum(), (gap > 0.10 + EPS).sum()]


def in_window(p):
    # copy makes the small table independent of the original.
    return p.loc[(p.strike / p.spot).between(0.75, 1.00), KEY + ["bid", "ask"]].copy()


def compare(a, b, label, results, ends):
    # Use only common keys and refuse duplicates in either feed.
    pairs = a.merge(b, on=KEY, suffixes=("_a", "_b"), validate="one_to_one")
    db = pairs.bid_a - pairs.bid_b
    da = pairs.ask_a - pairs.ask_b
    day = pairs.quote_datetime.str[:10]
    # .isin tests membership in the set of last trading dates of each month.
    frame = pd.DataFrame({"day": day, "end": day.isin(ends),
                          "both": (db.abs() < EPS) & (da.abs() < EPS),
                          "mid": ((db + da) / 2).abs(), "width": da - db,
                          "reference": pairs.ask_b - pairs.bid_b})
    results[label].append(frame)


def show(label, a):
    # Mean of True/False is the fraction that meets the condition.
    w = a.width.abs()
    print("%-28s %4d %7d %7.3f %7.3f %7.3f %7.3f %8.4f %8.4f %7.3f %7.3f" %
          (label, a.day.nunique(), len(a), 100 * a.both.mean(), 100 * (w < EPS).mean(),
           100 * (a.mid <= .10 + EPS).mean(), 100 * (w <= .10 + EPS).mean(),
           a.width.mean(), w.mean(), w.quantile(.95), 100 * a.width.sum() / a.reference.sum()))


def main():
    curve = rates()
    # The calendar gives the final options time even on early closes.
    cal = pd.read_csv(COB / "method/sessions.csv", index_col="Date")
    ends = set(cal.groupby(cal.index.str[:7]).apply(lambda month: month.index.max()))
    # Each new year or time group starts at zero. Columns follow the print headers.
    puts = defaultdict(lambda: np.zeros(5, dtype=int))
    intervals = defaultdict(lambda: np.zeros(3, dtype=int))
    matches = defaultdict(list)
    for month in sorted(set(cal.index.str[:7])):
        year = int(month[:4])
        books = {"Cobweb": read_month(COB / "clean", month)}
        if year >= 2010:
            books["DX"] = read_month(DX / "clean", month)
        if year == 2012:
            books["Cboe"] = read_month(CBOE, month)
        sample = {}
        for name, book in books.items():
            time = book.quote_datetime.str[11:16]
            day = book.quote_datetime.str[:10]
            close = day.map(cal.end).str[:2] + ":00"
            if name == "Cobweb":
                parts = {"final": book}
            else:
                # Use the same half hours in DX and Cboe and exclude the opening.
                intra = (time > "09:30") & (time < close) & time.str[3:].isin(["00", "30"])
                parts = {"intra": book.loc[intra], "close": book.loc[time == close]}
                if name == "Cboe":
                    parts["final"] = book.loc[time == day.map(cal.end)]
            for clock, part in parts.items():
                label = (name, clock, year)
                p = part.loc[part.option_type == "P"]
                put_tests(p, label, puts)
                parity(part, p, curve, label, intervals)
                sample[name, clock] = in_window(p)
        cob = sample["Cobweb", "final"]
        # Align by day only for the explicitly different-time comparisons.
        shifted = cob.copy()
        shifted["quote_datetime"] = shifted.quote_datetime.str[:13] + ":00:00"
        if year >= 2010:
            compare(shifted, sample["DX", "close"], "Cobweb-DX " + str(year), matches, ends)
        if year == 2012:
            for clock in ["intra", "close"]:
                compare(sample["DX", clock], sample["Cboe", clock], "DX-Cboe " + clock, matches, ends)
            compare(cob, sample["Cboe", "final"], "Cobweb-Cboe final", matches, ends)
            compare(shifted, sample["Cboe", "close"], "Cobweb-Cboe close", matches, ends)
    print("source time year | puts any order slope convexity | parity groups failed gap>0.10")
    for label in sorted(puts):
        print(*label, "|", *puts[label], "|", *intervals[label])
    print("2010-12 DX intraday totals", sum(v for k, v in puts.items() if k[:2] == ("DX","intra")),
          sum(v for k, v in intervals.items() if k[:2] == ("DX","intra")))
    print("2003-12 Cobweb totals", sum(v for k, v in puts.items() if k[0] == "Cobweb"),
          sum(v for k, v in intervals.items() if k[0] == "Cobweb"))
    print("pair | days pairs both% width=% mid<=.10% width<=.10% meanDW meanAbsDW p95AbsDW totalDW%")
    for label, pieces in matches.items():
        a = pd.concat(pieces, ignore_index=True)   # Stack months, giving rows new numbers.
        show(label, a)
        show(label + " month-end", a.loc[a.end])
        show(label + " other", a.loc[~a.end])     # ~ means 'not'.


if __name__ == "__main__":
    main()
