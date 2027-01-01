"""
CHECK: the at-the-money volatility of the strategy, worked out a second way (24 December 2026).

What this file is for:
    make_volatility.py (Backtests/Alprime_Strategy/work/spot/) finds for every snapshot, root and expiry the put whose strike
    is nearest to the index (Data/13_atm_vol_spot.csv). This script does the same for three months of the Cboe data, in
    another way and straight from Data/04_greeks: it goes through the puts row by row and remembers the nearest one.

    The only rule it leaves out is the broken quote: the original then takes the next nearest strike. So the two may differ
    only where a broken quote was skipped. There the original must have a strike that is farther away.

    The three months are a choice: a calm one, the crash of March 2020, and August 2024 with its jump of the VIX.

Data licence: it prints only counts. It only reads.

HOW TO RUN IT (from the main folder, a few minutes: the price files are large)
    python -B checks/check_spot_atm_vol.py
"""

import pandas as pd                            # reads the CSV files as tables


# ----------------------------------------------------------------- settings

MONTHS = ["2012-06", "2020-03", "2024-08"]     # the months that are checked (a choice)
PRICES = "Data/04_greeks/spx_"                 # the prices with volatility and delta, one file for each month
STORED = "Data/13_atm_vol_spot.csv"            # the volatilities to be checked
LIMIT = 0.02                                   # the strike at most 2% of the index away from the index
ROWS_AT_ONCE = 1_000_000                       # the large files are read in pieces of this many rows


# ----------------------------------------------------------------- the second way

def nearest_puts(month):
    """
    Goes through all puts of one month.
    Returns a dictionary: (snapshot, root, expiry) -> (distance, strike, volatility) of the nearest put.
    """

    columns = ["quote_datetime", "root", "expiration", "strike", "option_type", "mid", "spot", "iv", "delta"]
    nearest = {}
    # chunksize: the file comes in pieces, so it never fills the memory
    for piece in pd.read_csv(PRICES + month + ".csv", usecols=columns, chunksize=ROWS_AT_ONCE):
        close = (piece["strike"] - piece["spot"]).abs() <= LIMIT * piece["spot"]             # True: at most 2% away
        # True: a put with a middle price, a volatility and a delta. notna = the cell is not empty, & = and
        usable = (piece["option_type"] == "P") & piece["mid"].notna() & piece["iv"].notna() & piece["delta"].notna()
        piece = piece[close & usable]          # keeps only the rows with True in both
        for row in piece.itertuples():         # one put at a time
            key = (row.quote_datetime, row.root, row.expiration)
            distance = abs(row.strike - row.spot)                # index points
            if key not in nearest:             # the first put of this expiry at this snapshot
                nearest[key] = (distance, row.strike, row.iv)
                continue
            best_distance, best_strike, best_iv = nearest[key]
            # nearer than the best one so far, or equally near with a lower strike
            if distance < best_distance or (distance == best_distance and row.strike < best_strike):
                nearest[key] = (distance, row.strike, row.iv)
    return nearest


def is_stock_close(snapshot, early_days):
    """True for the snapshot at the stock close: 16:00, or 13:00 on an early-close day. It is never used."""

    if snapshot[:10] in early_days:            # the first 10 characters are the date
        return snapshot[11:] == "13:00:00"
    return snapshot[11:] == "16:00:00"


# ----------------------------------------------------------------- the comparison

def check_rejections(month, rejected):
    """Confirm the three conditions directly for each closer put that was skipped."""
    if not rejected:
        return 0
    # These intermediate files come from the local extract step. Only load our own cache.
    cache = pd.read_pickle("C:/Dokumente/Masterarbeit_local/spot/near/cboe/" + month + ".pkl")
    candidates = cache["chosen"]
    checked = 0
    for key, strike in rejected:
        time, root, expiry = key
        # Match all four identifiers. Each comparison must refer to exactly one contract.
        same = ((candidates["quote_datetime"] == time) & (candidates["root"] == root)
                & (candidates["expiration"] == expiry) & (candidates["strike"] == strike))
        choices = candidates[same]
        if len(choices) != 1:
            raise ValueError("No unique comparison for the nearest strike")
        row = choices.iloc[0]             # the only matching row
        bid, ask, iv = row.bid1, row.ask1, row.iv1
        if pd.isna(bid):                 # no comparison one snapshot back
            bid, ask, iv = row.bid2, row.ask2, row.iv2
        old_width = ask - bid
        width = row.ask - row.bid
        move = abs(row.ask + row.bid - ask - bid) / 2
        if abs(row.iv - iv) > 0.03 and width > 3 * old_width and width - old_width > move:
            checked += 1
    return checked


def main():
    stored = pd.read_csv(STORED, usecols=["quote_datetime", "root", "expiration", "atm_iv", "strike", "spot"])
    total = 0                                  # values compared
    different = 0                              # another strike or another volatility
    farther = 0                                # of these: the stored strike is farther away (a broken quote was skipped)
    only_here = 0                              # found here, but not stored
    only_there = 0                             # stored, but not found here
    verified = 0
    for month in MONTHS:
        rejected = []
        nearest = nearest_puts(month)

        # the last snapshot of every day tells whether it was an early-close day
        last = {}
        for snapshot, root, expiration in nearest:
            date = snapshot[:10]
            last[date] = max(last.get(date, ""), snapshot[11:])  # "" is smaller than every time
        early_days = []
        for date in last:
            if last[date] == "13:15:00":
                early_days.append(date)

        part = stored[stored["quote_datetime"].str[:7] == month]               # the stored values of this month
        seen = set()                           # the keys that are stored
        for row in part.itertuples():
            key = (row.quote_datetime, row.root, row.expiration)
            seen.add(key)
            if key not in nearest:
                only_there = only_there + 1
                continue
            distance, strike, iv = nearest[key]
            total = total + 1
            if strike != row.strike or iv != row.atm_iv:
                different = different + 1
                rejected.append((key, strike))
                if abs(row.strike - row.spot) > distance:
                    farther = farther + 1
        for key in nearest:
            if key not in seen and not is_stock_close(key[0], early_days):
                only_here = only_here + 1
        verified += check_rejections(month, rejected)
        print(month, "done, stored values:", len(part), flush=True)

    print("values compared:", total, "| different:", different, "| of these the stored strike is farther away:", farther)
    print("Closer puts meeting all three conditions:", verified)
    if verified != different or farther != different or only_here or only_there:
        raise ValueError("Unexplained difference in the at-the-money series")
    print("found here but not stored:", only_here, "| stored but not found here:", only_there)


if __name__ == "__main__":                     # only when this file is started directly
    main()
