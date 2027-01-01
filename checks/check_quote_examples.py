"""Check the two illustrative changes in historical quotes in the thesis.

The examples were selected in earlier runs. Only print the number of
comparisons and the number that agree. Never print the underlying records.
"""

import pandas as pd


def matches(row, jump, change, move, broken, ratio=None):
    old_width = row.ask_before - row.bid_before
    new_width = row.ask - row.bid
    movement = abs(row.ask + row.bid - row.ask_before - row.bid_before) / 2
    iv_change = row.iv - row.iv_before
    widened = new_width - old_width
    flag = abs(iv_change) > 0.03 and new_width > 3 * old_width and widened > movement
    return (round(100 * iv_change, 1) == jump and round(widened, 2) == change
            and round(movement, 2) == move and flag == broken
            and (ratio is None or round(new_width / old_width, 1) == ratio))


def main():
    # The times and strikes identify the two examples in the previous strategy's logs.
    cases = {("2020-04-03 10:00:00", 1990): (-7.3, 38.60, 16.70, True, None),
             ("2024-08-05 09:45:00", 5010): (7.0, 13.50, 115.15, False, 6.4)}
    found = set()
    for run in ["base_mid", "base_cross", "p15_mid", "p15_cross"]:
        table = pd.read_csv("results/quotes_" + run + ".csv")
        # itertuples gives named fields for each row.
        for row in table.itertuples():
            key = row.time, row.strike
            if key in cases and matches(row, *cases[key]):
                found.add(key)
    print("Examples checked:", len(cases), "| matching changes:", len(found))
    if len(found) != len(cases):
        raise ValueError("One or more examples could not be confirmed")


if __name__ == "__main__":
    main()
