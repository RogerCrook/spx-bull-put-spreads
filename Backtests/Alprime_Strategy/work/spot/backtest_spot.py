"""Alprime's strategy on the S&P 500.

Use run_spot.py to select the data, execution prices and trading rules.
The settings below include alternatives used in earlier work. For the thesis
we sell the put nearest to S * exp(-sigma * sqrt(tau)). We use the forward
to calculate implied volatilities and index deltas. The long put's target
is a fraction of S below the unrounded short put target.

The main loop first values any open position and checks for an exit. It can
then open another position at the same observation. Both legs and any
earlier quotes used for comparison are recorded in private files.
"""

import numpy as np
import pandas as pd

from s06_greeks import spread_delta        # reuse the function from s06_greeks.py
from s03_rates import load_rates, rate_for  # reuse the T-bill rates from s03_rates.py


# ---- files ------------------------------------------------------------

ATM_FILE = "Data/05_atm_vol.csv"           # input: ATM volatility per slice
VOL30_FILE = "Data/06_vol30.csv"           # input: daily 30-day vol (from s09_vol_series.py)
GREEKS_FOLDER = "Data/04_greeks"           # input: stage 2 output, one file per month

# ---- the strategy (thesis, table "The complete strategy specification") ---

K1 = 1.0                                   # short put, in standard deviations below F
K2 = 2.3                                   # long put, in standard deviations below F
HOW_MANY_SPREADS = 2                       # n, the number of spreads
TARGET_DAYS = 30                           # target maturity
MAX_DAYS = 90                              # maturity cap
# the delta band: loss exit at delta0 + BAND_LOSS, profit exit at delta0 - BAND_PROFIT.
# BAND_PROFIT = None means "no profit exit": hold until the loss or gamma exit.
# (Base case: both 0.10. Other values are the pre-registered variants.)
BAND_LOSS = 0.10
BAND_PROFIT = 0.10
EXIT_FRACTION = 0.5                        # f in the gamma exit
EXIT_FLOOR_DAYS = 10                       # tau_min in the gamma exit
MULTIPLIER = 100                           # one SPX index point is worth 100 dollars
RECOVERY_FRACTION = 1.0                    # lambda: how much of the deficit to cover

# How the amount to recover (the "deficit") is updated after each trade:
#   "latest"     (base case, decided 2026-10-08): after a loss, the deficit
#                becomes THAT loss, replacing whatever was left; after a profit
#                it shrinks by the profit, never below 0.
#   "cumulative" (sensitivity case, not run; the definition of an early draft): losses
#                add up, profits pay them down, never below 0.
#   "none"       (sensitivity case, not run): no recovery, always the 30-day spread.
RECOVERY_MODE = "latest"

STRESS_WINDOW = 252                        # past days used for the stress percentile
STRESS_PERCENTILE = 0.80                   # the stress level
CASH_RATE_DAYS = 91                        # the cash earns the 3-month T-bill rate

# The stress flag always uses the 30-day vol, whatever the base maturity is.
# Kept separate from TARGET_DAYS on purpose: a variant with a 45-day base
# maturity must not change what counts as stress.
STRESS_VOL_DAYS = 30

# The shortest expiry allowed when the stress flag is on at an entry (10 Mio
# variant "stress60", added 2026-12-08, "Backtests/Alprime_Strategy/work/README.md"):
#   None: (old) the stress flag is only recorded; every entry looks from TARGET_DAYS.
#   60:   in stress the entry looks from 60 days instead of TARGET_DAYS (still at
#         most MAX_DAYS). An entry whose flag is empty (fewer than STRESS_WINDOW
#         days of history) counts as no stress.
STRESS_MIN_DAYS = None

# What a recovery in stress must bring in, when STRESS_MIN_DAYS is set (10 Mio
# variant "Book E with 60-day spreads in stress", added 2026-12-08):
#   "shortest_allowed": (as in the Book L stress runs) the credit of the shortest
#                       ALLOWED expiry (in stress: at least STRESS_MIN_DAYS) + L
#   "thirty_days":      ("30-day credit + L") the credit of the 30-day
#                       position (the shortest expiry with at least TARGET_DAYS,
#                       built at the same snapshot) + L, while only expiries from
#                       STRESS_MIN_DAYS on may be opened. Only for RECOVERY_LEVER
#                       "maturity" (Book E).
STRESS_RECOVERY_BASE = "shortest_allowed"

# Circuit breaker after a chain of losses (10 Mio variant, added 2026-12-08,
# "Backtests/Alprime_Strategy/work/README.md", section "Circuit breaker after a chain of losses"):
#   None: (old) the next position is opened at once, after any exit.
#   3:    after a loss exit that is the 3rd or later loss exit in a row, no new
#         position for the rest of that day; the book re-enters at the first usable
#         snapshot of the next trading day. A profit or gamma exit resets the count.
PAUSE_AFTER_LOSSES = None

# No new position at the snapshot after the stock close (10 Mio variant, added
# 2026-12-08, "Backtests/Alprime_Strategy/work/README.md", section "No new entries at the snapshot after the
# stock close"):
#   False: (old) a position may be opened at every snapshot used, also at 16:15
#          (13:15 on early-close days), the last one of the day.
#   True:  no new position at that snapshot; the next one opens at the first
#          usable snapshot of the next trading day. Exits there stay allowed.
NO_ENTRY_AFTER_CLOSE = False

# Trading hours for the Cboe data.
#   TRADE_FROM  None:       (old) trades are possible at every snapshot used.
#               "10:00:00": no trade before this time (the snapshot itself is allowed).
#   TRADE_UNTIL the last snapshot at which a trade is possible, by the time of the
#               stock close. Only used when TRADE_FROM is set. On an early-close day
#               (stock close 13:00) it is 12:45, the last snapshot before the close,
#               as 15:45 is on a normal day (a choice).
# Outside these hours an open position is still valued (its mark, the broken-quote
# test), but exit signals are counted only and no trade takes place. An exit that would be due there
# is tested again, with the new quotes, at the next snapshot inside the hours.
TRADE_FROM = None
TRADE_UNTIL = {"16:00:00": "15:45:00", "13:00:00": "12:45:00"}

# "mid": trade at the mid quote (base case).
# "cross": sell at the bid and buy at the ask (crossing the spread).
# "share": (1 Mio version, added 2026-12-02) every trade fills a share
#          FILL_SHARE of the way from the mid to the quoted price:
#              selling at  mid - FILL_SHARE * (ask - bid) / 2
#              buying at   mid + FILL_SHARE * (ask - bid) / 2
#          FILL_SHARE = 0 trades like "mid", FILL_SHARE = 1 like "cross".
EXECUTION = "mid"
FILL_SHARE = 0.5                           # only read when EXECUTION = "share"

# ---- the end of the day (decided 2026-10-23) ---------------------------------
# True = the fix is on (base case from 2026-10-23); False = the old behaviour.

# The stock-close rule: take no decision at the snapshot of the stock close (16:00, or 13:00 on
# early-close days), because the option quotes there are unreliable.
SKIP_CLOSE_SNAPSHOT = True

# The official close (the index level after the close) is handled in the data since 2026-10-27,
# see the description at the top. Nothing to switch here any more.

# ---- broken option quotes (decided 2026-10-25) -----------------------------
# "on":    (base case from 2026-10-25) a leg whose quote is broken is treated
#          like a missing quote: no exit test and no new mark while held, no
#          opening at that snapshot
# "count": the test is measured for every leg we hold or open and written to
#          QUOTES_FILE, but nothing changes: the trades are those of "off"
# "off":   quotes are used as they come (the old behaviour, before 2026-10-25)
QUOTE_RULE = "on"

# A quote is broken when ALL THREE hold, against the same option's quote at the
# previous snapshot used (the stock-close snapshot is never used):
#   its implied vol moved by more than BROKEN_VOL_JUMP (0.03 = 3 vol points)
#   its bid/ask spread is more than BROKEN_WIDTH_RATIO times as wide as then
#   it widened more than its mid moved (a side ran away; in a real move the
#   whole quote shifts)
# Fixed 2026-10-25 from the "count" runs only (how often it would fire),
# before any "on" run was made. None = not chosen.
BROKEN_VOL_JUMP = 0.03
BROKEN_WIDTH_RATIO = 3

# How far back the broken-quote test looks
#   "one": (old) compare with the previous snapshot used only. If the option had
#          no quote there, the quote now is not tested.
#   "two": compare with the previous snapshot used. If the option's quote there
#          was broken or missing, compare with the snapshot used before that one,
#          whatever its quote, and go no further back. If it has no quote there
#          either, the quote now is not tested.
#          (A choice of the code, as in checks/check_after_gaps.py: at a snapshot
#          where one leg is missing, the leg that is still quoted is tested too,
#          only so that its status is known at the next snapshot.)
QUOTE_LOOKBACK = "one"

# ---- the book of a fixed capital (the 3 Mio version, decided 2026-12-01) ------

# "two_spreads": (old) always HOW_MANY_SPREADS spreads.
# "capital":     n spreads per cycle, so that at entry the position moves like
#                TARGET_DELTA * CAPITAL dollars of index:
#                    n = TARGET_DELTA * CAPITAL / (MULTIPLIER * delta_one_spread * S)
#                rounded to the nearest whole number (a choice), at least 1, and
#                made smaller if the margin of the n spreads would be above
#                CAPITAL (a choice; it never happens in the reported trades).
SIZING = "two_spreads"
CAPITAL = 3_000_000                        # dollars: the capital (with CAPITAL_MODE "reinvest": the capital at the start)
TARGET_DELTA = 0.3                         # capital delta at entry

# What the book's capital is (10 Mio version, added 2026-12-08, "Backtests/Alprime_Strategy/work/README.md",
# section "Reinvesting the P&L"). Only read when SIZING is not "two_spreads".
#   "fixed":    (old) C = CAPITAL always: profits are paid out, losses topped up.
#   "reinvest": nothing is paid out or topped up. At every entry the capital is
#                   C = CAPITAL + the P&L of all closed cycles + all T-bill interest so far
#               ("so far" = up to the end of the day before, because a day's
#               interest is added when the day is finished). This C sizes the
#               position (n), caps its margin, and is the C of its portfolio delta
#               until it closes (the exits use the C at entry). Each day's T-bill
#               interest is earned on C as it was at the end of the day before.
CAPITAL_MODE = "fixed"

# "relative":      (old) exits at delta0 - BAND_PROFIT and delta0 + BAND_LOSS
# "capital_fixed": exits at fixed levels of the capital delta Delta_C(t):
#                  profit when Delta_C <= EXIT_PROFIT_AT, loss when >= EXIT_LOSS_AT.
#                  The gamma exit is the same in both.
EXIT_MODE = "relative"
EXIT_PROFIT_AT = 0.20
EXIT_LOSS_AT = 0.40

# The unit of the deficit L:
# "points":  (old) index points of the whole position
# "dollars": dollars. The maturity rule then compares the dollar credits of the
#            candidate positions (each with its own n) with
#            the dollar credit of the 30-day position + L.
DEFICIT_UNIT = "points"

# ---- the 1 Mio version (decided 2026-12-01) ---------------------------------------
# (SIZING above also takes "margin": n = the largest whole number of spreads
#  whose margin n * margin_one is at most CAPITAL. EXIT_MODE also takes
#  "pair_fixed", DEFICIT_UNIT also "points_per_pair", see below.)

# "sd":    (old) the sold put at K1 standard deviations below the forward
# "delta": the sold put at the listed strike, above the bought put, whose delta
#          per two spreads 2 * (delta_long - delta_short) is nearest
#          TARGET_PAIR_DELTA. If two strikes are equally near, the first one in
#          the data's order is taken (a choice; as find_put does).
# "simple_spot": (spot, 2026-12-24) the sold put at S * (1 - sigma * sqrt(tau)): one standard
#          deviation in percent of the index, below the index (linear approximation)
# "exp_spot": (spot, 2026-12-24) the sold put at S * exp(-sigma * sqrt(tau)), as "sd" with the
#          index S in place of the forward F
STRIKE_MODE = "sd"
TARGET_PAIR_DELTA = 0.30

# Where the BOUGHT put's target strike is (10 Mio version, added 2026-12-07):
# "sd":             (old) F * exp(-K2 * sigma * sqrt(tau)), K2 standard deviations
#                   below the forward
# "share_of_index": the sold put's target minus LONG_GAP_SHARE * S, a fixed share
#                   of the index S at this snapshot
LONG_STRIKE_MODE = "sd"
LONG_GAP_SHARE = 0.0676                        # a fraction of S; only read with "share_of_index"

# When L > 0 the thesis uses "long_strike". The sold put and expiry stay
# fixed. Each wider spread is sized again. The test compares total dollar
# credits and gives no guarantee that the next cycle will cover the loss.
# Earlier versions also allowed a change of expiry.
RECOVERY_LEVER = "maturity"
LONG_STRIKE_MAX_SD = 4.0                       # standard deviations below the forward, at most
LONG_STRIKE_STEP_SD = 0.05                     # one step of the search, standard deviations
# With LONG_STRIKE_MODE "share_of_index" the search grows the GAP instead
# (10 Mio variant "gapmild", added 2026-12-07): LONG_GAP_SHARE, then
# + LONG_GAP_STEP_SHARE, + 2 * LONG_GAP_STEP_SHARE, ... up to LONG_GAP_MAX_SHARE.
LONG_GAP_STEP_SHARE = 0.0025                   # one step: 0.25% of S
LONG_GAP_MAX_SHARE = 0.135                     # the gap at most 13.5% of S

# What the recovery position must bring in, per two spreads (RECOVERY_LEVER
# "long_strike" only; 10 Mio version, added 2026-12-07):
#   "credit_plus_deficit": (the first long-leg variant) the normal credit + L
#   "deficit_only":        (the "mild" recovery) at least L; if the normal position
#                          already brings in L, it is taken as it is
RECOVERY_TARGET = "credit_plus_deficit"

# Safety net against a position that can never close (10 Mio version, added
# 2026-12-07 after the frozen no-limit runs): True = if the sold put is quoted
# and the bought put has no quote on or after the gamma exit day, the bought put
# is valued at 0 with delta 0, so the gamma exit can close the position.
# False = the old behaviour (wait).
SAFETY_NET = False

# EXIT_MODE "pair_fixed": profit when the delta per two spreads is at or below
# PAIR_EXIT_PROFIT_AT, loss when it is at or above PAIR_EXIT_LOSS_AT
# (the "absolute band" of the thesis's planned sensitivity cases)
PAIR_EXIT_PROFIT_AT = 0.20
PAIR_EXIT_LOSS_AT = 0.40

# PAIR_EXIT_PROFIT_AT = None means "no profit exit" (variants v1 and v4,
# "1 Mio/README.md"): the position closes only by the loss or the gamma exit.

# What happens when the BOUGHT put of a held position has no quote (no row with a
# mid and a delta; stage 1 drops puts with a bid below 0.025, so a bought put far
# out of the money can vanish from the data):
#   "wait":      (old) no decision at that snapshot, as for any missing leg. If the
#                put never comes back, the position can never close (this froze the
#                old variant without a profit exit, backtest_status.md "p0 bug").
#   "worthless": the bought put is valued at 0 with a delta of 0 (its bid is below
#                0.025 anyway) and the snapshot is used as usual. Only for the
#                bought put; a missing SOLD put still means "wait". (Decided for the
#                1 Mio variants, 2026-12-01.)
#   "worthless_if_cheap":
#                the bought put is valued at 0 with a delta of 0 only if its last
#                quote had a mid of at most LONG_LEG_ZERO_MAX_MID index points, so it
#                has most likely vanished because it became worthless. Otherwise
#                it is treated like any missing leg ("wait"): no decision at that
#                snapshot. Reason: on 24 Aug 2015 at 10:00 a bought put had no
#                quote at all (bid 0 / ask 0 in the raw file) while it was worth
#                about 44 points; "worthless" valued it at 0 and closed the position
#                with a far too large loss.
LONG_LEG_MISSING = "wait"
LONG_LEG_ZERO_MAX_MID = 0.10                   # index points; only read with "worthless_if_cheap"

# DEFICIT_UNIT "points_per_pair": the deficit in index points per two spreads.
# After a cycle of n spreads with P&L pnl (points of all n spreads) the deficit
# is updated with pnl * 2 / n, and the maturity rule compares the credits per two
# spreads, credit * 2 / n, of the candidate positions.

# ---- the old data (cobweb and optionsdx, added 2026-12-21) ------------------
# Every switch is off by default; then this file does the same as ../Code/s11_backtest.py.

# A table with one row for every trading day and three columns: date, index_close (the
# official close, index points) and last_check (the time of the day's last check).
#   None:   (old) only days with prices exist
#   a file: the account has a value and earns interest on every day of the table, also on
#           days without prices. A day on which the position has no valid value at the last
#           check is marked in EQUITY_FILE (value_missing).
SESSIONS_FILE = None

# No 30-day volatility, because all expiries are on one side of 30 days:
#   None: (old) no value: it counts as no stress, and a position may be opened
#   21:   take the ATM volatility of the expiry nearest to 30 days, if it is at most
#         21 days away from 30. If there is none, no position is opened at this check.
VOL30_MAX_GAP = None

# A put of the position has a price but no delta:
#   False: (old) it is treated like a put without a price
#   True:  if both puts have a price, the position is valued at their mids and nothing is
#          traded at this check. If one has no price at all: the rules of LONG_LEG_MISSING.
MID_WITHOUT_DELTA = False

# A position that is still open on the last day its options can be traded:
#   False: (old) nothing happens (it never happened in the published runs)
#   True:  it is settled at the end of that day with the index close (settle_if_due).
#          Needs SESSIONS_FILE and DEFICIT_UNIT "dollars".
SETTLE_AT_EXPIRY = False

# True: the price files have a column delta_source: "forward" (the usual delta), "index"
# (this expiry had no forward, the index stood in for it) or "none". A position is only ever
# opened with "forward"; the checks and exits that used "index" are counted.
READ_DELTA_SOURCE = False

# Additional checks used for the spot version when REVIEW_RULES is True.
#   - rule 1:  a spread can only be opened if its credit, at the fill price, is above 0 and below
#              the gap between its strikes, and if its value at mid is below the gap too. Otherwise it
#              counts as one that can not be built.
#   - rule 8:  for a new opening the broken-quote test does not compare with an earlier quote whose
#              volatility was made with the index (delta_source "index"): it counts as missing.
#   - rule 8:  if only one of the two puts has a delta and its quote is broken, the position is not
#              valued at mid either.
#   - rule 10: the last mid of the bought put is its last one that was not broken. (A put without
#              a delta can not be tested, it counts as not broken: a choice.)
# False: (old) as in the published runs.
REVIEW_RULES = False
credit_rejections = []                         # one entry for each spread refused by rule 1 because of its credit (emptied by main)
mid_rejections = []                            # the same for its value at mid: the credit was right, the value at mid was not

# ---- spot (added 2026-12-24) -------------------------------------------------

# The folder with the puts of the expiries that have no forward, one file for each month (Cboe data):
#   None:     the price files already have them, with the column delta_source (cobweb, optionsdx)
#   a folder: the price files (Data/04_greeks) only have expiries with a forward. The others are added from here,
#             their delta was made with the index in place of the forward. Only read with READ_DELTA_SOURCE.
INDEX_PUTS_FOLDER = None

# ---- output files -------------------------------------------------------
# The file names carry the settings, so runs with different settings do not
# overwrite each other, e.g. "trades_mid_latest.csv", "trades_cross_latest.csv".

RUN_NAME = EXECUTION + "_" + RECOVERY_MODE

# a run with one of the two data rules switched off says so in its name, so
# it never overwrites the results with both rules on
if not SKIP_CLOSE_SNAPSHOT:
    RUN_NAME = RUN_NAME + "_without_close_rule"
# "count" trades like "off", but also writes the quote test to QUOTES_FILE
if QUOTE_RULE == "off":
    RUN_NAME = RUN_NAME + "_without_quote_rule"
if QUOTE_RULE == "count":
    RUN_NAME = RUN_NAME + "_quote_rule_counted"
TRADES_FILE = "trades_" + RUN_NAME + ".csv"        # one row per finished trade
EQUITY_FILE = "equity_" + RUN_NAME + ".csv"        # one row per trading day
QUARTERS_FILE = "quarters_" + RUN_NAME + ".csv"    # one row per quarter
QUOTES_FILE = "quotes_" + RUN_NAME + ".csv"        # the quote test, one row per leg and snapshot
MISSING_FILE = "missing_" + RUN_NAME + ".csv"      # one row per held snapshot with a leg missing
POSITIONS_FILE = "positions_" + RUN_NAME + ".csv"  # old data: the position at the end of every day (only with SESSIONS_FILE)
COUNTS_FILE = "counts_" + RUN_NAME + ".csv"        # old data: how often each new rule was used (only with SESSIONS_FILE)

# ---- test settings ----------------------------------------------------

# For a test, list the months to run, e.g. ["2021-06"].
# An empty list means: run every month.
TEST_MONTHS = []


# ======================================================================
#  Prices
# ======================================================================

def price_when_selling(row):
    """The price we receive when we SELL this option."""

    if EXECUTION == "mid":
        return row["mid"]
    if EXECUTION == "share":
        half_width = (row["ask"] - row["bid"]) / 2.0     # half the bid/ask spread
        return row["mid"] - FILL_SHARE * half_width      # part of the way down to the bid
    return row["bid"]                      # "cross": a buyer only pays the bid


def price_when_buying(row):
    """The price we pay when we BUY this option."""

    if EXECUTION == "mid":
        return row["mid"]
    if EXECUTION == "share":
        half_width = (row["ask"] - row["bid"]) / 2.0     # half the bid/ask spread
        return row["mid"] + FILL_SHARE * half_width      # part of the way up to the ask
    return row["ask"]                      # "cross": a seller only accepts the ask


# ======================================================================
#  Opening a position
# ======================================================================

def find_put(puts, strike_wanted):
    """
    Find the listed put whose strike is closest to the strike we want.

      puts          : table of puts for ONE slice (one time, root, expiry)
      strike_wanted : the target strike, for example 5437.3

    Returns the one row (as a Series) of the closest put.
    """

    # the strikes that exist in this slice, as a plain array of numbers
    listed_strikes = puts["strike"].values

    # how far each listed strike is from the one we want
    gaps = np.abs(listed_strikes - strike_wanted)

    # the position (0, 1, 2, ...) of the smallest gap
    best_position = np.argmin(gaps)

    # return the row at that position (.iloc means "by position", not by label)
    return puts.iloc[best_position]


def find_put_by_pair_delta(puts, long_put):
    """
    The sold put for STRIKE_MODE "delta": of the listed puts with a strike above
    the bought put, the one whose delta per two spreads

        2 * (delta_long - delta_short)

    is nearest TARGET_PAIR_DELTA.

      puts     : table of puts for ONE slice (one time, root, expiry), all with
                 a delta and a mid
      long_put : the row of the bought put

    Returns the row of the sold put, or None if no strike is above the bought put.
    Example: bought put delta -0.035, sold put candidates -0.175 / -0.184 / -0.194
             -> 0.280 / 0.298 / 0.318 -> the second one (0.298 is nearest 0.30)
    """

    best_row = None                            # the best candidate so far
    best_gap = None                            # how far its pair delta is from the target

    # iterrows: one row at a time ("_" is the row label, not needed)
    for _, row in puts.iterrows():

        if row["strike"] <= long_put["strike"]:
            continue                           # must be above the bought put

        # delta of two spreads with this sold put (spread_delta of s06_greeks)
        pair_delta = spread_delta(row["delta"], long_put["delta"], 2)

        gap = abs(pair_delta - TARGET_PAIR_DELTA)

        # strictly nearer than the best so far: so on a tie the first one stays
        if best_gap is None or gap < best_gap:
            best_row = row
            best_gap = gap

    return best_row


def build_spread(expiry_row, puts_now, capital, k2_override=None, gap_share_override=None):
    """
    Work out the spread the rule would open on ONE expiry, at this snapshot.

      expiry_row         : one row of the ATM table (root, expiration, dte, forward, atm_iv)
      puts_now           : all puts of this snapshot
      capital            : the capital C this position is sized on, dollars: CAPITAL,
                           or with CAPITAL_MODE "reinvest" the capital at this entry
                           (added 2026-12-08; before, CAPITAL was used directly)
      k2_override        : None (the usual rule), or a number of standard deviations
                           below the forward for the bought put (RECOVERY_LEVER
                           "long_strike", 10 Mio version)
      gap_share_override : None (the usual rule), or the gap between the two
                           targets as a share of S (the search of the variant
                           "gapmild", 10 Mio version)

    Returns a dictionary describing the spread, or None if it cannot be built.
    """

    F = expiry_row["forward"]                  # forward price of this expiry
    sigma = expiry_row["atm_iv"]               # ATM volatility of this expiry
    dte = expiry_row["dte"]                    # days to expiry
    tau = dte / 365.0                          # time to expiry in years

    # ---- the puts of this expiry that we could actually trade ------------

    # True/False columns: same root, same expiry
    same_root = puts_now["root"] == expiry_row["root"]
    same_expiry = puts_now["expiration"] == expiry_row["expiration"]

    # True where there is a delta and a mid price (notna = "not empty")
    has_delta = puts_now["delta"].notna()
    has_price = puts_now["mid"].notna()

    # & means "and": keep the rows where all four are True
    puts = puts_now[same_root & same_expiry & has_delta & has_price]

    if len(puts) < 2:                          # we need at least two strikes
        return None

    # ---- the two target strikes (thesis, equation of the entry rule) -----

    one_sd = sigma * np.sqrt(tau)              # sigma * sqrt(tau)

    if STRIKE_MODE == "simple_spot":           # spot: linear approximation, S * (1 - sigma * sqrt(tau))
        if one_sd >= 1:                        # the target would be 0 or below (volatility above 200% at 90 days)
            return None
        target_short = puts["spot"].iloc[0] * (1.0 - one_sd)     # S at this snapshot (.iloc[0]: the first row)
    elif STRIKE_MODE == "exp_spot":            # spot: S * exp(-sigma * sqrt(tau))
        target_short = puts["spot"].iloc[0] * np.exp(-one_sd)
    else:
        target_short = F * np.exp(-K1 * one_sd)

    if k2_override is not None:
        # the bought put at k2_override standard deviations below the forward
        # (the search of choose_long_strike, RECOVERY_LEVER "long_strike")
        target_long = F * np.exp(-k2_override * one_sd)
    elif gap_share_override is not None:
        # the bought put gap_share_override * S below the sold put's target
        # (the search of choose_long_strike with LONG_STRIKE_MODE "share_of_index")
        spot_now = puts["spot"].iloc[0]        # S at this snapshot (.iloc[0]: the first row)
        target_long = target_short - gap_share_override * spot_now
    elif LONG_STRIKE_MODE == "share_of_index":
        # the index S at this snapshot (the same in every row of one snapshot;
        # .iloc[0] = the first row, by position)
        spot_now = puts["spot"].iloc[0]
        # the bought put a fixed share of the index below the sold put's target
        target_long = target_short - LONG_GAP_SHARE * spot_now
    else:
        # (old) K2 standard deviations below the forward
        target_long = F * np.exp(-K2 * one_sd)

    # snap the bought put's target to the nearest listed strike
    long_put = find_put(puts, target_long)

    if STRIKE_MODE in ["sd", "simple_spot", "exp_spot"]:
        # (old) the sold put: snap its target to the nearest listed strike
        short_put = find_put(puts, target_short)
    else:
        # "delta": the sold put whose delta per two spreads is nearest TARGET_PAIR_DELTA
        short_put = find_put_by_pair_delta(puts, long_put)
        if short_put is None:                  # no strike above the bought put
            return None

    # the short strike must be above the long strike, otherwise it is no spread
    if short_put["strike"] <= long_put["strike"]:
        return None

    # ---- credit, entry delta and margin --------------------------------

    # credit of ONE spread: we receive the short put, we pay for the long put
    credit_one = price_when_selling(short_put) - price_when_buying(long_put)

    # the width of one spread and its margin, the most ONE spread can lose (dollars)
    width = short_put["strike"] - long_put["strike"]
    margin_one = (width - credit_one) * MULTIPLIER

    # old data (REVIEW_RULES, rule 1): the credit must be above 0 and below the gap (index points)
    if REVIEW_RULES and (credit_one <= 0 or credit_one >= width):
        credit_rejections.append(1)            # only counted
        return None

    # the value of the spread at mid must be below the gap too, as in the program of TrendBand: otherwise
    # it could not lose anything at mid, so one of the two prices is wrong. (At a fill of f = 0.25 the credit
    # is a little lower than the value at mid, so the credit alone does not show it.)
    if REVIEW_RULES and short_put["mid"] - long_put["mid"] >= width:
        mid_rejections.append(1)               # only counted
        return None

    # the index S at this snapshot (the same in every row of one snapshot)
    spot = short_put["spot"]

    # ---- how many spreads (SIZING) ---------------------------------------

    if SIZING == "two_spreads":
        n = HOW_MANY_SPREADS                   # the old rule: always 2
    elif SIZING == "margin":
        # as many spreads as the capital can back as margin:
        # the largest whole n with n * margin_one <= capital
        # (int() of a positive number cuts off the decimals, i.e. rounds down)
        if margin_one <= 0:                    # a credit at or above the width: not a real
            return None                        # spread price, expiry not usable (never expected)
        n = int(capital / margin_one)

        if n < 1:                              # not even one spread fits: expiry not usable
            return None
    else:
        # delta of ONE spread (positive: the sold put counts with a minus sign)
        delta_one = spread_delta(short_put["delta"], long_put["delta"], 1)

        if delta_one <= 0:                     # cannot size on a delta of 0 or less:
            return None                        # treat the expiry as not usable (never expected)

        # n = TARGET_DELTA * C / (MULTIPLIER * delta_one_spread * S), C = capital
        n_exact = TARGET_DELTA * capital / (MULTIPLIER * delta_one * spot)

        n = int(round(n_exact))                # nearest whole number of spreads (a choice)

        if n < 1:                              # at least one spread
            n = 1

        # the margin of the n spreads must fit into the capital (a choice):
        # take one spread less until it does
        while n > 1 and n * margin_one > capital:
            n = n - 1

    # ---- credit, entry delta and margin --------------------------------

    # credit of all spreads together, in index points
    credit = n * credit_one

    # the delta of the whole position at entry (thesis: Delta_0), for n spreads
    delta0 = spread_delta(short_put["delta"], long_put["delta"], n)

    # the capital delta at entry: dollars of index the position moves like,
    # as a share of the capital. Delta_C = MULTIPLIER * delta0 * S / C, C = capital
    capital_delta0 = MULTIPLIER * delta0 * spot / capital

    # the gamma exit: close when dte falls to max(f * dte0, 10 days)
    exit_days = max(EXIT_FRACTION * dte, EXIT_FLOOR_DAYS)

    # margin = the most we can lose: (width - credit) per spread, in dollars
    margin = (width - credit_one) * MULTIPLIER * n

    # what it would cost to close the position, valued at the MID quote.
    # This is the "mark" used for the daily equity curve. Right after opening
    # at mid it equals the credit, so the position starts at zero profit.
    mark = n * (short_put["mid"] - long_put["mid"])

    return {
        "root": expiry_row["root"],
        "expiration": expiry_row["expiration"],
        "dte0": dte,
        "exit_days": exit_days,
        "forward0": F,
        "atm_iv0": sigma,
        "target_short": target_short,
        "target_long": target_long,
        "strike_short": short_put["strike"],
        "strike_long": long_put["strike"],
        "iv_short0": short_put["iv"],
        "iv_long0": long_put["iv"],
        "delta0": delta0,
        # the delta per two spreads at entry (the 0.3 of the 1 Mio version)
        "pair_delta0": spread_delta(short_put["delta"], long_put["delta"], 2),
        "n_spreads": n,                        # how many spreads (2 in the old rule)
        "spot0": spot,                         # the index S at entry
        "capital_delta0": capital_delta0,      # Delta_C at entry
        "credit": credit,
        "credit_mid": mark,    # the credit if we had traded at mid (= the mark at entry)
        "margin": margin,
        "mark": mark,
    }


def credit_in_deficit_unit(spread):
    """
    A spread's credit in the unit the deficit L is kept in (DEFICIT_UNIT), so that
    the two can be added and compared (RECOVERY_LEVER "long_strike"):
      "points_per_pair": index points per two spreads, credit * 2 / n
      "dollars":         dollars of all n spreads, credit * MULTIPLIER
                         (10 Mio version, added 2026-12-07: Book L in dollars)
    Example: a credit of 900 index points for 100 spreads -> 18.0 per two
    spreads, or $90,000.
    """

    if DEFICIT_UNIT == "dollars":
        return spread["credit"] * MULTIPLIER       # credit = index points of all n spreads
    return spread["credit"] * 2 / spread["n_spreads"]


def choose_long_strike(expiry_row, puts_now, target, deficit, capital):
    """
    RECOVERY_LEVER "long_strike": the spread on the target's expiry, with the
    bought put moved down until its credit reaches the target's credit + deficit,
    both in the unit of the deficit (credit_in_deficit_unit: index points per two
    spreads, or dollars).

      expiry_row : the ATM row of the target's expiry
      puts_now   : all puts of this snapshot
      target     : the normal spread (bought put at K2 standard deviations, or
                   the 6.76% gap)
      deficit    : L, index points per two spreads or dollars (DEFICIT_UNIT)
      capital    : the capital C of this entry, dollars (passed on to build_spread)

    Returns (spread, rule, value): the spread chosen; "covered" if the normal
    position already brings in enough (RECOVERY_TARGET "deficit_only"),
    "long_leg" if a moved bought put does, "long_leg_cap" if even the limit does
    not; and how far the bought put went: standard deviations (LONG_STRIKE_MODE
    "sd") or the gap as a share of S ("share_of_index").

    Example ("sd", "credit_plus_deficit"): target credit 9.0 per two spreads,
    L = 3.0 -> the first k2 of 2.35, 2.40, ..., 4.00 whose spread brings in at
    least 12.0 per two spreads.
    Example ("share_of_index", "deficit_only"): L = 25 and the normal credit 20 ->
    the first gap of 7.01%, 7.26%, ..., 13.26%, 13.5% of S whose spread brings in
    at least 25 per two spreads.
    """

    # the normal position's credit, in the unit of the deficit
    target_value = credit_in_deficit_unit(target)

    # the search moves either k2 (standard deviations) or the gap (a share of S)
    if LONG_STRIKE_MODE == "share_of_index":
        start = LONG_GAP_SHARE
        step_size = LONG_GAP_STEP_SHARE
        limit = LONG_GAP_MAX_SHARE
    else:
        start = K2
        step_size = LONG_STRIKE_STEP_SD
        limit = LONG_STRIKE_MAX_SD

    # what the position must bring in, in the unit of the deficit
    if RECOVERY_TARGET == "deficit_only":
        credit_needed = RECOVERY_FRACTION * deficit
        if target_value >= credit_needed:
            return target, "covered", start    # the normal position already covers L
    else:
        credit_needed = target_value + RECOVERY_FRACTION * deficit

    last_spread = target                       # the furthest spread built so far
    last_value = start
    value = start
    while value < limit - 1e-9:                # 1e-9: room for rounding
        # the next value, never past the limit; rounded to 6 decimals, so that
        # 2.3 + 34 * 0.05 is exactly 4.0 and the last gap step is exactly 13.5%
        value = round(min(value + step_size, limit), 6)

        if LONG_STRIKE_MODE == "share_of_index":
            spread = build_spread(expiry_row, puts_now, capital, gap_share_override=value)
        else:
            spread = build_spread(expiry_row, puts_now, capital, k2_override=value)
        if spread is None:                     # cannot be built at this value: try the next
            continue

        last_spread = spread
        last_value = value
        if credit_in_deficit_unit(spread) >= credit_needed:
            return spread, "long_leg", value   # the first (nearest) bought put that is enough

    # none was enough: the furthest one that could be built, the rest of L is carried
    return last_spread, "long_leg_cap", last_value


def choose_later_expiry(spread_rows, puts_now, base, deficit, capital, widest_first):
    """
    RECOVERY_LEVER "long_strike_then_maturity", step 2 (10 Mio variant, added
    2026-12-09): the bought put at the limit gap (LONG_GAP_MAX_SHARE, 13.5%) on the
    expiries after the normal one, shortest first; the first whose dollar credit
    is at least the normal position's + L.

      spread_rows  : the ATM rows of the allowed expiries, shortest first (the first is the normal one)
      puts_now     : all puts of this snapshot
      base         : the normal position (its dollar credit + L is the target)
      deficit      : L, dollars
      capital      : the capital C of this entry, dollars
      widest_first : step 1's spread, the normal expiry at the limit gap

    Returns (spread, rule): "recovery" for the first later expiry that is enough;
    otherwise "cap" with the longest later expiry that could be built (SPX before
    SPXW at equal days); "long_leg_cap" with widest_first if none could be built.

    Example: normal credit $80,000, L = $40,000 -> the shortest later expiry whose
    13.5% spread brings in at least $120,000.
    """

    dollars_needed = base["credit"] * MULTIPLIER + RECOVERY_FRACTION * deficit   # normal credit + L, dollars

    built = []                                 # the later spreads at the limit gap, shortest first
    for expiry_row in spread_rows[1:]:         # [1:]: every expiry but the first (the normal one)
        spread = build_spread(expiry_row, puts_now, capital, gap_share_override=LONG_GAP_MAX_SHARE)
        if spread is None:                     # cannot be built on this expiry: try the next
            continue
        spread["gap_used"] = LONG_GAP_MAX_SHARE
        if spread["credit"] * MULTIPLIER >= dollars_needed:
            return spread, "recovery"          # the shortest later expiry that is enough
        built.append(spread)

    if len(built) == 0:                        # no later expiry could be built
        return widest_first, "long_leg_cap"    # stay with step 1's spread; the rest of L is carried

    longest_dte = built[-1]["dte0"]            # [-1]: the last one, the longest expiry
    for spread in built:
        if spread["dte0"] == longest_dte:      # the first with that dte: SPX before SPXW
            return spread, "cap"


def thirty_day_target(atm_now, puts_now, capital):
    """
    The 30-day position at this snapshot: the spread on the shortest expiry with
    at least TARGET_DAYS (and at most MAX_DAYS) days that can be built, sized on
    `capital`. Used as the recovery's target in stress when STRESS_RECOVERY_BASE
    is "thirty_days" (added 2026-12-08).

    Returns the spread (a dictionary), or None if no such expiry can be built.
    """

    # the same choice of expiries as open_position makes outside stress
    long_enough = atm_now["dte"] >= TARGET_DAYS
    short_enough = atm_now["dte"] <= MAX_DAYS
    has_vol = atm_now["atm_iv"].notna()
    candidates = atm_now[long_enough & short_enough & has_vol]
    candidates = candidates.sort_values(["dte", "root"])     # shortest first, SPX before SPXW

    for _, expiry_row in candidates.iterrows():
        spread = build_spread(expiry_row, puts_now, capital)
        if spread is not None:                 # the first one that can be built
            return spread
    return None


def open_position(when, atm_now, puts_now, deficit, capital, stress_now):
    """
    Open a new position at this snapshot.

      when       : the snapshot time, as text, e.g. "2021-06-08 10:00:00"
      atm_now    : the rows of the ATM table at this snapshot
      puts_now   : all puts at this snapshot
      deficit    : L, the loss still to be recovered (>= 0), in index points or
                   in dollars (DEFICIT_UNIT)
      capital    : the capital C this position is sized on, dollars (CAPITAL, or
                   with CAPITAL_MODE "reinvest" the capital at this entry)
      stress_now : the stress flag at this snapshot: True, False, or None if it
                   cannot be judged (only read when STRESS_MIN_DAYS is set)

    Returns the position (a dictionary), or None if nothing could be opened.

    The maturity rule (thesis, "Maturity selection"):
      - the "target" spread is the one on the SHORTEST expiry with at least
        30 days (closest to the target from above);
      - with no deficit, we open the target spread;
      - with a deficit, we open the spread on the SHORTEST expiry (up to 90 days)
        whose credit is at least  target credit + lambda * deficit;
      - if no expiry is long enough for that, we open the LONGEST one up to 90
        days, and the rest of the deficit is carried forward.
    """

    # the shortest expiry we may use: TARGET_DAYS (30), or STRESS_MIN_DAYS (60)
    # when the stress flag is on (variant "stress60"). "stress_now is True" is
    # False for both False and None, so an empty flag counts as no stress.
    min_days = TARGET_DAYS
    if STRESS_MIN_DAYS is not None and stress_now is True:
        min_days = STRESS_MIN_DAYS

    # the expiries we are allowed to use: min_days (30) to 90 days, with a fitted ATM vol
    long_enough = atm_now["dte"] >= min_days
    short_enough = atm_now["dte"] <= MAX_DAYS
    has_vol = atm_now["atm_iv"].notna()

    candidates = atm_now[long_enough & short_enough & has_vol]

    # shortest first; if SPX and SPXW have the same dte, "SPX" sorts first,
    # so SPX is preferred (a choice, see backtest_design.md)
    candidates = candidates.sort_values(["dte", "root"])

    # ---- build the spread on every candidate expiry ---------------------
    # (only the ones that can actually be built go into the list)

    spreads = []                               # one dictionary per usable expiry
    spread_rows = []                           # the ATM row of each spread in `spreads`, same order

    for _, expiry_row in candidates.iterrows():

        spread = build_spread(expiry_row, puts_now, capital)

        if spread is not None:                 # "is not None" = we got a spread
            spreads.append(spread)
            spread_rows.append(expiry_row)

        # with no deficit the first one that works is all we need,
        # so stop here and save the time of building the others.
        # With RECOVERY_LEVER "long_strike" the expiry never changes: the first is enough too.
        if len(spreads) == 1 and (deficit == 0 or RECOVERY_LEVER == "long_strike"):
            break

    if len(spreads) == 0:
        return None                            # no expiry worked at this snapshot

    # ---- choose the maturity --------------------------------------------

    target = spreads[0]                        # shortest expiry: the target spread

    # The spread the recovery's target is measured from. As always: the shortest
    # allowed one (target). With STRESS_RECOVERY_BASE "thirty_days", in stress and
    # with a deficit: the 30-day position, built separately, although only
    # expiries from STRESS_MIN_DAYS on may be opened (2026-12-08: "30-day
    # credit + L"). If it cannot be built, the shortest allowed spread stands in.
    recovery_base = target
    if (STRESS_MIN_DAYS is not None and stress_now is True and deficit > 0
            and STRESS_RECOVERY_BASE == "thirty_days" and RECOVERY_LEVER == "maturity"):
        thirty = thirty_day_target(atm_now, puts_now, capital)
        if thirty is not None:
            recovery_base = thirty

    if deficit == 0:
        chosen = target
        rule = "target"
    elif RECOVERY_LEVER == "long_strike":
        # the same expiry and sold put, the bought put moved down (10 Mio variant)
        if DEFICIT_UNIT not in ["points_per_pair", "dollars"]:
            raise ValueError("RECOVERY_LEVER 'long_strike' needs DEFICIT_UNIT 'points_per_pair' or 'dollars'")
        chosen, rule, value_used = choose_long_strike(spread_rows[0], puts_now, target, deficit, capital)
        if LONG_STRIKE_MODE == "share_of_index":
            chosen["gap_used"] = value_used    # the gap used, a share of S
        else:
            chosen["k2_used"] = value_used     # how far the bought put went, standard deviations
    elif RECOVERY_LEVER == "long_strike_then_maturity":
        # (10 Mio variant, 2026-12-09) step 1: on the normal expiry the bought
        # put moves down from LONG_GAP_SHARE (9%) to LONG_GAP_MAX_SHARE (13.5%), as
        # with "long_strike"; step 2: if even 13.5% is not enough, the 13.5% spread
        # on the later expiries, the shortest one that is enough
        if DEFICIT_UNIT != "dollars" or LONG_STRIKE_MODE != "share_of_index":
            raise ValueError("RECOVERY_LEVER 'long_strike_then_maturity' needs DEFICIT_UNIT "
                             "'dollars' and LONG_STRIKE_MODE 'share_of_index'")
        chosen, rule, value_used = choose_long_strike(spread_rows[0], puts_now, target, deficit, capital)
        chosen["gap_used"] = value_used        # the gap used, a share of S
        if rule == "long_leg_cap":             # step 1 was not enough: step 2
            chosen, rule = choose_later_expiry(spread_rows, puts_now, target, deficit, capital, chosen)
    else:
        chosen = None

        if DEFICIT_UNIT == "points":
            # (old) the deficit is in index points of the whole position
            credit_needed = recovery_base["credit"] + RECOVERY_FRACTION * deficit

            # spreads is sorted shortest first, so the first one that is enough
            # is the shortest one that is enough
            for spread in spreads:
                if spread["credit"] >= credit_needed:
                    chosen = spread
                    rule = "recovery"
                    break                      # stop at the first one that is enough
        elif DEFICIT_UNIT == "points_per_pair":
            # the deficit is in index points per two spreads: compare the credits
            # per two spreads, credit * 2 / n (credit = index points of n spreads)
            target_per_pair = recovery_base["credit"] * 2 / recovery_base["n_spreads"]
            credit_needed = target_per_pair + RECOVERY_FRACTION * deficit

            for spread in spreads:
                spread_per_pair = spread["credit"] * 2 / spread["n_spreads"]
                if spread_per_pair >= credit_needed:
                    chosen = spread
                    rule = "recovery"
                    break                      # the shortest one that is enough
        else:
            # the deficit is in dollars. Each candidate has its own n, so compare
            # the dollar credits: credit (index points of n spreads) * MULTIPLIER
            dollars_needed = recovery_base["credit"] * MULTIPLIER + RECOVERY_FRACTION * deficit

            for spread in spreads:
                if spread["credit"] * MULTIPLIER >= dollars_needed:
                    chosen = spread
                    rule = "recovery"
                    break                      # the shortest one that is enough

        if chosen is None:
            # none is enough: take the longest one. [-1] is the last in the list,
            # i.e. the longest dte.
            longest_dte = spreads[-1]["dte0"]

            # if SPX and SPXW both list that dte, the list has SPX first, so take
            # the FIRST spread with that dte to keep preferring SPX
            for spread in spreads:
                if spread["dte0"] == longest_dte:
                    chosen = spread
                    break

            rule = "cap"

    chosen["entry_time"] = when
    chosen["maturity_rule"] = rule             # "target", "recovery" or "cap" (or "long_leg", "long_leg_cap";
                                               # "long_strike_then_maturity" uses all five)
    chosen["target_credit"] = recovery_base["credit"]   # credit the recovery is measured from (the 30-day spread), for the record
    chosen["deficit_at_entry"] = deficit
    chosen["skipped"] = 0                      # snapshots where a leg was missing
    chosen["skipped_broken"] = 0               # snapshots skipped for a broken quote

    # STRESS_RECOVERY_BASE "thirty_days": the days to expiry of the spread the
    # target was measured from, so a check can see the rule at work (30-ish days
    # in stress with a deficit; 60 or more only if no 30-day spread could be
    # built). Only in that mode, so other runs keep exactly their columns.
    if STRESS_RECOVERY_BASE == "thirty_days":
        chosen["recovery_base_days"] = recovery_base["dte0"]

    # CAPITAL_MODE "reinvest": remember the capital this position was sized on;
    # the exits use it until the position is closed (capital_of). Only in that
    # mode, so the files of the fixed-capital runs keep exactly their columns.
    if CAPITAL_MODE == "reinvest":
        chosen["capital_at_entry"] = capital

    return chosen


# ======================================================================
#  The stress flag (recorded only, it does not change any decision)
# ======================================================================

def thirty_day_vol(atm_now):
    """
    The 30-day ATM volatility at this snapshot, interpolated in total variance
    between the two expiries that bracket 30 days. Same method as s09_vol_series.py.

    Returns a number, or nan if 30 days is not bracketed.
    """

    rows = atm_now[atm_now["atm_iv"].notna()]

    if len(rows) == 0:
        return np.nan

    # if both SPX and SPXW offer the same dte, average them:
    # group by dte, take the mean of atm_iv within each group.
    # as_index=False keeps dte as an ordinary column.
    rows = rows.groupby("dte", as_index=False)["atm_iv"].mean()

    rows = rows.sort_values("dte")             # shortest first, np.interp needs it

    expiries = rows["dte"].values              # .values = plain array of numbers
    vols = rows["atm_iv"].values

    # we cannot interpolate if everything is on one side of 30 days
    if expiries.min() > STRESS_VOL_DAYS or expiries.max() < STRESS_VOL_DAYS:

        # old data (VOL30_MAX_GAP): the nearest expiry stands in, if it is near enough.
        # All expiries are on one side of 30 days, so there is exactly one nearest.
        if VOL30_MAX_GAP is not None:
            days_away = np.abs(expiries - STRESS_VOL_DAYS)     # distance from 30 days, for each expiry
            nearest = np.argmin(days_away)                     # the position (0, 1, ...) of the smallest
            if days_away[nearest] <= VOL30_MAX_GAP:
                return float(vols[nearest])

        return np.nan

    taus = expiries / 365.0
    total_variance = (vols ** 2) * taus        # variance = sigma^2 * tau

    target_tau = STRESS_VOL_DAYS / 365.0

    # straight lines between the points, read off at 30 days
    variance_at_30 = np.interp(target_tau, taus, total_variance)

    return float(np.sqrt(variance_at_30 / target_tau))


def vol30_is_replaced(atm_now):
    """
    Old data: True if no expiry with an ATM volatility is on one side of 30 days, so that
    thirty_day_vol() had to take the nearest expiry (or found none). Only used for counting.
    """

    days = atm_now[atm_now["atm_iv"].notna()]["dte"]           # the days to expiry with a volatility
    if len(days) == 0:
        return True
    return bool(days.min() > STRESS_VOL_DAYS or days.max() < STRESS_VOL_DAYS)


def stress_threshold(date, vol_dates, vol_values):
    """
    The stress threshold for one day: the 80th percentile of the daily 30-day
    vols of the 252 days strictly BEFORE this date (thesis, "Stress indicator").

      date       : text like "2020-03-12"
      vol_dates  : all dates of Data/06_vol30.csv, as a sorted array of text
      vol_values : the 30-day vol of each of those dates

    Returns a number, or nan if there are fewer than 252 days before the date.
    """

    # searchsorted finds where this date would go in the sorted list of dates:
    # everything before that position is strictly earlier than the date.
    # (Dates as text "YYYY-MM-DD" sort in the same order as in time.)
    position = np.searchsorted(vol_dates, date, side="left")

    if position < STRESS_WINDOW:               # not enough history yet
        return np.nan

    # the 252 days before the date (the slice stops one short of position)
    past = vol_values[position - STRESS_WINDOW: position]

    # np.percentile wants the level in percent (80), not as a fraction (0.80)
    return float(np.percentile(past, STRESS_PERCENTILE * 100))


# ======================================================================
#  Watching a position
# ======================================================================

def find_leg(puts_now, position, strike):
    """
    Find one leg of the open position at this snapshot.

    Returns the row, or None if the option is not quoted at this snapshot
    or has no delta or price.
    """

    same_root = puts_now["root"] == position["root"]
    same_expiry = puts_now["expiration"] == position["expiration"]
    same_strike = puts_now["strike"] == strike

    rows = puts_now[same_root & same_expiry & same_strike]

    if len(rows) == 0:                         # not in the data at this snapshot
        return None

    row = rows.iloc[0]                         # the first (and only) matching row

    # np.isnan is True for an empty number
    if np.isnan(row["delta"]) or np.isnan(row["mid"]):
        return None

    return row


def find_mid(puts_now, position, strike):
    """
    Old data: the mid price of one leg of the position at this snapshot, also if the put has
    no delta. Returns None if the put has no price here.
    """

    same_root = puts_now["root"] == position["root"]
    same_expiry = puts_now["expiration"] == position["expiration"]
    same_strike = puts_now["strike"] == strike

    rows = puts_now[same_root & same_expiry & same_strike]     # & = "and": all three must be True

    if len(rows) == 0:                         # not in the data at this snapshot
        return None
    mid = rows["mid"].iloc[0]                  # .iloc[0] = the first (and only) row, by position
    if np.isnan(mid):
        return None
    return float(mid)


def test_quote(leg_now, leg_before):
    """
    The broken-quote test for one leg (QUOTE_RULE).

      leg_now    : the leg's row at this snapshot
      leg_before : the same option's row at the previous snapshot used, or None

    Returns (broken, vol_jump, width_ratio). With no earlier quote, or with the
    limits not chosen yet (None), the quote is never called broken.
    """

    # nothing to compare with (first snapshot, or the option was not quoted
    # then): not broken. np.nan is numpy's "empty number", written as an empty
    # cell in the CSV, so the two measures are left blank.
    if leg_before is None:
        return False, np.nan, np.nan

    # how far the implied vol moved, in vol points as a fraction (0.05 = 5 points)
    vol_jump = abs(leg_now["iv"] - leg_before["iv"])

    # how many times wider the bid/ask spread is now. ask > bid in every row
    # (a stage 1 filter), so the width before is never 0.
    width_now = leg_now["ask"] - leg_now["bid"]
    width_before = leg_before["ask"] - leg_before["bid"]
    width_ratio = width_now / width_before

    if BROKEN_VOL_JUMP is None or BROKEN_WIDTH_RATIO is None:
        return False, vol_jump, width_ratio

    # how much wider the quote got, and how far its mid moved (abs: up or down)
    widened = width_now - width_before
    mid_now = (leg_now["bid"] + leg_now["ask"]) / 2
    mid_before = (leg_before["bid"] + leg_before["ask"]) / 2
    moved = abs(mid_now - mid_before)

    broken = (vol_jump > BROKEN_VOL_JUMP
              and width_ratio > BROKEN_WIDTH_RATIO
              and widened > moved)

    return broken, vol_jump, width_ratio


def worthless_leg(position, short_leg):
    """
    A stand-in for a bought put that has no quote (LONG_LEG_MISSING "worthless"):
    price 0, delta 0, no implied volatility. It has the fields the rest of the
    backtest reads from a leg (the same names as a row of Data/04_greeks), and
    takes the time to expiry and the index S from the sold put of the same
    expiry at the same snapshot.

    Returns a dictionary (read with leg["mid"] etc., like a row).
    """

    return {
        "root": position["root"],
        "expiration": position["expiration"],
        "strike": position["strike_long"],
        "dte": short_leg["dte"],               # same expiry, same snapshot
        "spot": short_leg["spot"],             # the index S at this snapshot
        "bid": 0.0,                            # worth nothing: selling it brings 0
        "ask": 0.0,
        "mid": 0.0,
        "iv": np.nan,                          # no implied volatility (an empty number)
        "delta": 0.0,                          # no delta
    }


def earlier_quote(puts, position, strike, for_opening):
    """
    One put at an earlier snapshot, or None if it has no usable quote there. Old data (REVIEW_RULES):
    for a new opening (for_opening = True) a quote made with the index is not usable.
    """

    row = find_leg(puts, position, strike)
    if row is not None and REVIEW_RULES and READ_DELTA_SOURCE and for_opening:
        if row["delta_source"] == "index":
            return None
    return row


def quote_to_compare(position, strike, puts_before, puts_before2, status_before, for_opening=False):
    """
    The quote of one leg that the broken-quote test compares with (QUOTE_LOOKBACK).

      position      : the position (held, or about to be opened): root and expiry
      strike        : the leg's strike
      puts_before   : the puts of the previous snapshot used, or None
      puts_before2  : the puts of the snapshot used before that one, or None
      status_before : dictionary (root, expiration, strike) -> True if that
                      option's quote was broken at the previous snapshot used
                      (only options tested there are in it)
      for_opening   : True if this put is about to be opened (see earlier_quote)

    Returns the row to compare with, or None (nothing to compare with: the
    quote now is not tested).
    """

    # the same option at the previous snapshot used (None if not quoted there)
    before = None
    if puts_before is not None:
        before = earlier_quote(puts_before, position, strike, for_opening)

    if QUOTE_LOOKBACK == "one":                # (old) only one step back
        return before

    # was this option's quote broken at the previous snapshot used?
    # (an option not tested there counts as not broken)
    key = (position["root"], position["expiration"], strike)
    was_broken = False
    if key in status_before:
        was_broken = status_before[key]

    if before is not None and not was_broken:  # a good quote one step back: use it
        return before

    # broken or missing one step back: one more step back, and no further
    if puts_before2 is None:
        return None

    return earlier_quote(puts_before2, position, strike, for_opening)   # None if not quoted there either


def quote_record(when, kind, leg_name, leg_now, leg_before, vol_jump, width_ratio, action):
    """
    One row of QUOTES_FILE: the quote test for one leg at one snapshot.

      when        : the snapshot, e.g. "2020-04-03 10:00:00"
      kind        : "held" (a leg of the open position) or "entry" (a leg we
                    are about to open)
      leg_name    : "short" or "long"
      leg_now     : the leg's row at this snapshot
      leg_before  : the same option's row at the previous snapshot used, or None
      vol_jump, width_ratio : the two measures from test_quote
      action      : what the backtest did here (see the main loop)

    The rows are only for checking afterwards; nothing in the backtest reads them.
    """

    record = {
        "time": when,
        "kind": kind,                          # "held" or "entry"
        "leg": leg_name,                       # "short" or "long"
        "root": leg_now["root"],               # the contract: root, expiry, strike
        "expiration": leg_now["expiration"],
        "strike": leg_now["strike"],
        "bid": leg_now["bid"],                 # the quote now
        "ask": leg_now["ask"],
        "iv": leg_now["iv"],                   # its implied vol (stage 2)
        "delta": leg_now["delta"],
        "bid_before": np.nan,                  # the quote before: empty for now,
        "ask_before": np.nan,                  # filled in below if there was one
        "iv_before": np.nan,                   # (np.nan = numpy's "empty number")
        "vol_jump": vol_jump,
        "width_ratio": width_ratio,
        "action": action,                      # what the backtest did at this snapshot
    }

    if leg_before is not None:                 # there was an earlier quote
        record["bid_before"] = leg_before["bid"]
        record["ask_before"] = leg_before["ask"]
        record["iv_before"] = leg_before["iv"]

    return record


def capital_of(position):
    """
    The capital C a position's portfolio delta is measured on, dollars:
    CAPITAL (CAPITAL_MODE "fixed"), or the capital at the position's entry
    (CAPITAL_MODE "reinvest", fixed for the whole cycle; added 2026-12-08).

    Example ("reinvest"): a position opened when the book had made $250,000
    -> 10,250,000 until it is closed, whatever the book makes meanwhile.
    """

    if CAPITAL_MODE == "reinvest":
        return position["capital_at_entry"]
    return CAPITAL


def check_exit(position, short_leg, long_leg):
    """
    Test the three exit triggers (thesis, "The three exit rules").

    Returns "loss", "profit", "gamma", or None if the position stays open.
    The order only decides the label when two fire at the same snapshot.
    """

    n = position["n_spreads"]                  # how many spreads we hold

    delta_now = spread_delta(short_leg["delta"], long_leg["delta"], n)

    if EXIT_MODE == "relative":
        # (old) Delta_pos rises when the index falls, so a HIGH delta is the bad side
        if delta_now >= position["delta0"] + BAND_LOSS:
            return "loss"

        # the profit exit only exists if BAND_PROFIT is a number (not None)
        if BAND_PROFIT is not None:
            if delta_now <= position["delta0"] - BAND_PROFIT:
                return "profit"
    elif EXIT_MODE == "pair_fixed":
        # the delta per two spreads now (contract units), whatever n is
        pair_delta_now = spread_delta(short_leg["delta"], long_leg["delta"], 2)

        if pair_delta_now >= PAIR_EXIT_LOSS_AT:    # a HIGH delta is the bad side
            return "loss"

        # the profit exit only exists if PAIR_EXIT_PROFIT_AT is a number (not None)
        if PAIR_EXIT_PROFIT_AT is not None:
            if pair_delta_now <= PAIR_EXIT_PROFIT_AT:
                return "profit"
    else:
        # "capital_fixed": the capital delta now, with the index S now
        # Delta_C(t) = MULTIPLIER * delta_now * S(t) / C, C = capital_of(position)
        capital_delta_now = MULTIPLIER * delta_now * short_leg["spot"] / capital_of(position)

        if capital_delta_now >= EXIT_LOSS_AT:  # a HIGH delta is the bad side, as above
            return "loss"

        if capital_delta_now <= EXIT_PROFIT_AT:
            return "profit"

    # dte is whole calendar days, the same for every snapshot of one day
    if short_leg["dte"] <= position["exit_days"]:
        return "gamma"

    return None


def close_position(position, when, short_leg, long_leg, reason):
    """
    Close the position and return one finished-trade record (a dictionary).
    """

    n = position["n_spreads"]                  # how many spreads we hold

    # to close we BUY BACK the short put and SELL the long put
    cost_one = price_when_buying(short_leg) - price_when_selling(long_leg)

    cost = n * cost_one                        # all spreads, in index points

    pnl = position["credit"] - cost            # profit (+) or loss (-), index points

    delta_exit = spread_delta(short_leg["delta"], long_leg["delta"], n)

    # start from a copy of the position's own fields, then add the exit fields.
    # dict(position) makes a new dictionary, so the original is not changed.
    trade = dict(position)

    trade["exit_time"] = when
    trade["reason"] = reason
    trade["dte_exit"] = short_leg["dte"]
    trade["iv_short_exit"] = short_leg["iv"]
    trade["iv_long_exit"] = long_leg["iv"]
    trade["delta_exit"] = delta_exit
    trade["spot_exit"] = short_leg["spot"]     # the index S at the exit
    # the capital delta at the exit: MULTIPLIER * delta_exit * S / C, C = capital_of(position)
    trade["capital_delta_exit"] = MULTIPLIER * delta_exit * short_leg["spot"] / capital_of(position)
    # the delta per two spreads at the exit (contract units)
    trade["pair_delta_exit"] = spread_delta(short_leg["delta"], long_leg["delta"], 2)
    trade["cost"] = cost
    trade["pnl"] = pnl

    # The same trade valued at MID, to measure the cost of the bid/ask spread.
    # With EXECUTION = "mid" these equal credit, cost and pnl, and spread_cost is 0.
    cost_mid = n * (short_leg["mid"] - long_leg["mid"])
    pnl_mid = position["credit_mid"] - cost_mid

    trade["cost_mid"] = cost_mid
    trade["pnl_mid"] = pnl_mid
    trade["spread_cost"] = pnl_mid - pnl      # what trading away from mid cost on this trade (points)
    trade["pnl_dollars"] = pnl * MULTIPLIER
    trade["return_on_margin"] = pnl * MULTIPLIER / position["margin"]

    return trade


def interest_for_day(rates, date, previous_date, margin):
    """
    The T-bill interest earned on the margin since the previous trading day.

      rates         : the rate table from rates.load_rates()
      date          : today, text like "2020-03-12"
      previous_date : the previous trading day, or None on the very first day
      margin        : the margin (dollars) that was held since the previous day

    Returns (interest in dollars, the rate used).
    """

    # pd.Timestamp turns the text into a real date, which rate_for() needs.
    # The 3-month rate, already converted to continuous compounding by s03_rates.py.
    rate = rate_for(rates, pd.Timestamp(date), CASH_RATE_DAYS)

    if previous_date is None:
        return 0.0, rate                       # nothing held before the first day

    # calendar days since the previous trading day (3 over a normal weekend).
    # Subtracting two dates gives a time span; .days is its length in days.
    days = (pd.Timestamp(date) - pd.Timestamp(previous_date)).days

    # continuous compounding: 1 dollar grows to exp(rate * years) dollars
    interest = margin * (np.exp(rate * days / 365.0) - 1.0)

    return interest, rate


def finish_day(date, previous_date, position, realised, interest_total,
               margin_held, deficit, rates, interest_capital):
    """
    Make the equity-curve row for one finished trading day.

      date             : the day that just finished
      previous_date    : the trading day before it (None on the first day)
      position         : the position open at the end of the day, or None
      realised         : P&L of all trades closed so far (dollars)
      interest_total   : all interest up to the PREVIOUS day (dollars)
      margin_held      : the margin held since the previous day (dollars)
      deficit          : the current deficit (index points)
      interest_capital : the capital held in T-bills since the previous day
                         (dollars): CAPITAL, or with CAPITAL_MODE "reinvest" the
                         capital at the end of the previous day (added 2026-12-08)

    Returns a dictionary, one row of equity.csv.
    """

    # interest earned since the previous day: (old) on the margin held overnight,
    # or, for a book of a capital, on the whole capital (all of it is in T-bills)
    if SIZING == "two_spreads":
        interest, rate = interest_for_day(rates, date, previous_date, margin_held)
    else:
        interest, rate = interest_for_day(rates, date, previous_date, interest_capital)

    interest_total = interest_total + interest

    if position is None:
        unrealised = 0.0
        margin = 0.0
    else:
        # profit so far on the open position, if we closed it at mid now:
        # what we received minus what it would cost to buy back
        unrealised = (position["credit"] - position["mark"]) * MULTIPLIER
        margin = position["margin"]

    total = realised + unrealised + interest_total

    row = {
        "date": date,
        "realised": realised,
        "unrealised": unrealised,
        "interest_today": interest,
        "interest_total": interest_total,
        "total_pnl": total,
        "margin": margin,
        "rate": rate,
        "deficit": deficit,
    }

    # CAPITAL_MODE "reinvest": two more columns (only in that mode, so the files
    # of the fixed-capital runs keep exactly their columns):
    #   interest_base: the capital that earned today's interest (dollars), so a
    #                  check can work out the T-bill return of the day,
    #                  interest_today / interest_base
    #   capital:       C at the end of today = CAPITAL + closed trades + interest,
    #                  the capital the next entries are sized on (dollars)
    if CAPITAL_MODE == "reinvest":
        row["interest_base"] = interest_capital
        row["capital"] = CAPITAL + realised + interest_total

    return row


def maximum_drawdown(profits, start):
    """Largest percentage fall, expressed as a negative fraction."""
    high = start
    worst = 0.0
    for profit in profits:
        value = start + profit
        high = max(high, value)
        worst = min(worst, value / high - 1)
    return worst


def period_returns(equity, column):
    """
    Return on margin per period (quarter or year).

      equity : the daily table, with columns pnl_day, margin and the label column
      column : "quarter" or "year", the label to group the days by

    For each period: return = (P&L of the period) / (average margin held in it),
    or (P&L of the period) / CAPITAL when SIZING = "capital", or with
    CAPITAL_MODE "reinvest" (P&L of the period) / (the book's value at the start
    of the period), the value being CAPITAL + all P&L so far with the open
    position at mid (added 2026-12-08).

    Returns a table with one row per period.
    """

    rows = []                                  # one dictionary per period goes in

    # groupby(column) gives one small table per quarter (or year), in order
    for period, one_period in equity.groupby(column):

        pnl = one_period["pnl_day"].sum()      # all the P&L made in this period
        mean_margin = one_period["margin"].mean()

        # (old) return on the average margin; for a book of a fixed capital,
        # return on the capital
        if SIZING == "two_spreads":
            period_return = pnl / mean_margin
        elif CAPITAL_MODE == "reinvest":
            # the book's value at the start of the period = CAPITAL + the total
            # P&L at the end of the day before the period's first day, which is
            # the first day's total minus that day's own P&L (.iloc[0]: the first row)
            total_before = one_period["total_pnl"].iloc[0] - one_period["pnl_day"].iloc[0]
            value_at_start = CAPITAL + total_before
            period_return = pnl / value_at_start
        else:
            period_return = pnl / CAPITAL

        rows.append({
            "period": period,
            "days": len(one_period),
            "pnl": pnl,
            "mean_margin": mean_margin,
            "return": period_return,
        })

    return pd.DataFrame(rows)


def update_deficit(deficit, pnl):
    """
    The new deficit after a trade with profit-and-loss pnl (index points,
    negative for a loss). See RECOVERY_MODE at the top for the three rules.

    Example with RECOVERY_MODE = "latest":
        deficit 0,   pnl -100  ->  100   (recover this loss)
        deficit 100, pnl -50   ->   50   (the new loss replaces the old one)
        deficit 50,  pnl +30   ->   20   (paid down by the profit)
        deficit 20,  pnl +30   ->    0   (never below 0)
    """

    if RECOVERY_MODE == "none":
        return 0.0                             # never anything to recover

    if RECOVERY_MODE == "cumulative":
        # losses add up (minus a negative pnl is a plus), profits pay down
        return max(deficit - pnl, 0.0)

    # RECOVERY_MODE == "latest"
    if pnl < 0:
        return -pnl                            # the loss itself, as a positive number
    else:
        return max(deficit - pnl, 0.0)         # paid down by the profit


# ======================================================================
#  The old data: the calendar and the settlement (2026-12-21)
# ======================================================================

def load_sessions():
    """
    Read SESSIONS_FILE. Returns a dictionary in the order of the days:
    date -> {"index_close": 1164.17, "last_check": "16:15:00", "checks": 1}   (checks: how many a day)
    """

    table = pd.read_csv(SESSIONS_FILE, float_precision="round_trip")           # round_trip: every decimal exactly as written
    table = table.sort_values("date")          # oldest first
    sessions = {}
    for _, row in table.iterrows():            # one row at a time; "_" is the row label, not needed
        sessions[row["date"]] = {"index_close": float(row["index_close"]), "last_check": row["last_check"],
                                 "checks": int(row["checks"])}
    return sessions


def snapshots_of_month(greeks, month, sessions):
    """
    The snapshots of one month in the order of time: pairs of (time, the puts at that time).
    With SESSIONS_FILE every trading day without any price is in the list too, as
    (date + " 00:00:00", None), so that the main loop sees that day.
    """

    if sessions is None:                       # (old) only the snapshots in the data
        return greeks.groupby("quote_datetime")

    snapshots = []
    days_with_prices = set()                   # a set: a collection without repeats
    for when, puts_now in greeks.groupby("quote_datetime"):
        if when[:10] not in sessions:          # the data and the calendar must agree
            raise ValueError("prices on a day that is not a trading day: " + when)
        snapshots.append((when, puts_now))
        days_with_prices.add(when[:10])

    for date in sessions:
        if date[:7] == month and date not in days_with_prices:
            snapshots.append((date + " 00:00:00", None))

    # sort() orders pairs by their first entry, the time. No time appears twice, so the
    # second entries (the tables) are never compared.
    snapshots.sort()
    return snapshots


def last_trading_day(root, expiration, sessions):
    """
    The last day on which an option can be traded, or None if the calendar ends before.

      SPX (monthly): settled with the opening prices of the Friday before the Saturday in
                     `expiration`. Its last trading day is the trading day before that.
      SPXW before 10 December 2010: also settled with the opening prices, of the expiry day.
      later SPXW, SPXQ: settled with the closing prices of the expiry day, traded until then.
    If the exchange is closed on the settlement day, it is the trading day before.
    Example: SPX with expiration Saturday 2008-10-18 -> settled on Friday 17, last trading day
    Thursday 2008-10-16.
    """

    days = list(sessions)                      # all dates, oldest first
    if expiration > days[-1]:                  # [-1] = the last one: the calendar ends before the expiry
        return None

    until_expiry = []                          # the trading days up to the expiry date, this day included
    for day in days:
        if day <= expiration:
            until_expiry.append(day)

    if root == "SPX" or (root == "SPXW" and expiration < "2010-12-10"):        # dates as text sort in the order of time
        return until_expiry[-2]                # [-2] = the one before the last
    return until_expiry[-1]


def settle_if_due(position, date, sessions, deficit, realised, trades):
    """
    Old data (SETTLE_AT_EXPIRY): at the end of `date`, settle a position whose options can not
    be traded any more. Each spread then costs what it is worth at the index close S:
        max(K_sold - S, 0) - max(K_bought - S, 0)      (index points, no bid/ask spread)
    Returns (position, deficit, realised): unchanged, or with the position closed. The trade
    is added to the list `trades`. The next position can open at the next check.

    Example: puts 1000 sold and 940 bought, S = 970: 30 - 0 = 30 points per spread.
    """

    if not SETTLE_AT_EXPIRY or position is None:
        return position, deficit, realised
    if position["last_trading_day"] is None or date < position["last_trading_day"]:
        return position, deficit, realised     # the options are still traded tomorrow

    S = sessions[date]["index_close"]
    sold_is_worth = max(position["strike_short"] - S, 0.0)
    bought_is_worth = max(position["strike_long"] - S, 0.0)
    cost = position["n_spreads"] * (sold_is_worth - bought_is_worth)       # all spreads, index points
    pnl = position["credit"] - cost            # profit (+) or loss (-), index points

    trade = dict(position)                     # a copy of the position's fields, then the exit fields
    trade["exit_time"] = date + " " + sessions[date]["last_check"]
    trade["reason"] = "settled"
    trade["dte_exit"] = (pd.Timestamp(position["expiration"]) - pd.Timestamp(date)).days
    for name in ["iv_short_exit", "iv_long_exit", "delta_exit", "capital_delta_exit", "pair_delta_exit"]:
        trade[name] = np.nan                   # a settlement has no volatility and no delta
    trade["spot_exit"] = S
    trade["cost"] = cost
    trade["pnl"] = pnl
    trade["cost_mid"] = cost                   # nothing is traded, so mid and fill are the same
    trade["pnl_mid"] = position["credit_mid"] - cost
    trade["spread_cost"] = trade["pnl_mid"] - pnl
    trade["pnl_dollars"] = pnl * MULTIPLIER
    trade["return_on_margin"] = pnl * MULTIPLIER / position["margin"]

    deficit = update_deficit(deficit, trade["pnl_dollars"])                # a loss counts for the widening as usual
    trade["deficit_after"] = deficit
    trades.append(trade)
    return None, deficit, realised + trade["pnl_dollars"]


def add_old_data_columns(row, position, date, sessions, positions, counts, counts_before):
    """
    Old data: more columns for the row of one day, and the position at its end.

      value_missing   : 1 if a position is held but has no valid value at the day's last check
                        (it keeps its last value), otherwise 0
      why_missing     : the reason at the last check: "no prices", "sold put", "bought put" or "broken quote"
      portfolio_delta : 100 * delta of the position * S / capital at entry, at the last check
                        with a delta (0 without a position)
      index_close     : the official close of the index
      count_...       : how much each counter of `counts` grew on this day
    `positions` is the list of the daily positions, needed for the crash curve. counts_before has the
    counters at the end of the day before and is brought up to date here.
    """

    for name in counts:
        row["count_" + name] = counts[name] - counts_before[name]
        counts_before[name] = counts[name]

    row["value_missing"] = 0
    row["why_missing"] = ""
    row["portfolio_delta"] = 0.0
    row["index_close"] = sessions[date]["index_close"]
    if position is None:
        return

    row["portfolio_delta"] = position["portfolio_delta"]
    if position["marked_at"] != date + " " + sessions[date]["last_check"]:
        row["value_missing"] = 1
        # if no reason was written down at the last check, that check had no prices at all
        row["why_missing"] = "no prices"
        if position["why_at"] == date + " " + sessions[date]["last_check"]:
            row["why_missing"] = position["why_missing"]

    positions.append({"date": date, "root": position["root"], "expiration": position["expiration"],
                      "strike_short": position["strike_short"], "strike_long": position["strike_long"],
                      "n_spreads": position["n_spreads"], "credit": position["credit"],
                      "mark": position["mark"], "marked_at": position["marked_at"]})


# ======================================================================
#  The main loop
# ======================================================================

def read_month(month):
    """Read the puts of one month from the Greeks folder."""

    path = GREEKS_FOLDER + "/spx_" + month + ".csv"    # e.g. "Data/04_greeks/spx_2021-06.csv"

    print("reading", path)

    # read only the columns we need (usecols), which saves a lot of memory.
    # quote_datetime and expiration stay as text, which is faster than dates.
    # (3 Mio version: "spot" added, the index S, needed for the capital delta)
    columns = ["quote_datetime", "root", "expiration", "dte", "strike",
               "option_type", "bid", "ask", "mid", "iv", "delta", "spot"]
    # old data: was the delta made with the forward or the index? (spot: the Cboe files do not have this column)
    if READ_DELTA_SOURCE and INDEX_PUTS_FOLDER is None:
        columns.append("delta_source")
    greeks = pd.read_csv(path, usecols=columns)

    # keep only puts, the strategy never trades calls
    greeks = greeks[greeks["option_type"] == "P"]

    # spot: the Cboe data. Every row here has a forward; the puts of the other expiries are added below them
    if READ_DELTA_SOURCE and INDEX_PUTS_FOLDER is not None:
        extra = pd.read_csv(INDEX_PUTS_FOLDER + "/spx_" + month + ".csv", usecols=columns)
        # np.where(condition, a, b): a where the condition is True, otherwise b
        greeks = greeks.assign(delta_source=np.where(greeks["delta"].notna(), "forward", "none"))
        if len(extra) > 0:
            extra = extra.assign(delta_source=np.where(extra["delta"].notna(), "index", "none"))
            greeks = pd.concat([greeks, extra], ignore_index=True)             # one table under the other

    return greeks


# ======================================================================
#  The end of the day (the stock-close rule)
# ======================================================================

def end_of_day_times(greeks):
    """
    For every day of one month: the time of the snapshot at the stock close.

    Normal days end at 16:15, so the close is 16:00. Early-close days (e.g. the
    day after Thanksgiving) end at 13:15, so the close is 13:00.

    Returns a dictionary: date -> close time, as text.
    """

    # the last snapshot of each day. The times are sorted (oldest first), so
    # for each date the last time we see is the last snapshot of that day.
    # unique() lists each snapshot time once.
    last_time = {}
    for when in sorted(greeks["quote_datetime"].unique()):
        date = when[:10]                       # "2020-03-16"
        last_time[date] = when[11:]            # "16:15:00" (overwritten until the last one)

    times = {}
    for date in last_time:
        if last_time[date] == "13:15:00":      # an early-close day
            times[date] = "13:00:00"
        else:                                  # a normal day
            times[date] = "16:00:00"

    return times


def main():

    print("loading", ATM_FILE, "...")

    # quote_datetime and expiration are kept as text on purpose (no parse_dates)
    atm = pd.read_csv(ATM_FILE)

    # the month as text, e.g. "2021-06" (the first 7 characters)
    atm["month"] = atm["quote_datetime"].str[:7]

    # the daily 30-day vols, for the stress threshold. Sorted by date, oldest
    # first, because stress_threshold() relies on the order.
    vol30 = pd.read_csv(VOL30_FILE)
    vol30 = vol30.sort_values("date")
    vol_dates = vol30["date"].values           # plain arrays, see stress_threshold()
    vol_values = vol30["vol30"].values

    # the T-bill rates (same function stage 2 used)
    rates = load_rates()

    # counter for the end-of-day handling, printed in the summary
    close_snapshots_skipped = 0                # stock-close rule: snapshots at the close not used

    # one row per held snapshot where a leg was missing, saved to MISSING_FILE
    missing_rows = []
    long_valued_at_zero = 0                    # snapshots with a vanished bought put valued at 0
    long_missing_not_cheap = 0                 # snapshots waited: bought put without a quote, last mid above LONG_LEG_ZERO_MAX_MID
    safety_net_used = 0                        # snapshots where SAFETY_NET valued a missing bought put at 0

    # the broken-quote test (QUOTE_RULE)
    if QUOTE_RULE == "on" and (BROKEN_VOL_JUMP is None or BROKEN_WIDTH_RATIO is None):
        raise ValueError("QUOTE_RULE = 'on' needs BROKEN_VOL_JUMP and BROKEN_WIDTH_RATIO")
    quote_rows = []                            # rows of QUOTES_FILE go in here
    puts_before = None                         # the puts of the previous snapshot used
    puts_before2 = None                        # the puts of the snapshot used before that (QUOTE_LOOKBACK "two")
    status_before = {}                         # (root, expiration, strike) -> broken? at the previous snapshot used
    held_broken = 0                            # snapshots skipped while holding (rule "on")
    entries_refused = 0                        # entries not made at a snapshot (rule "on")

    # decide which months to run
    if len(TEST_MONTHS) > 0:
        months = TEST_MONTHS
    else:
        # unique() lists each month once, sorted() puts them in time order
        months = sorted(atm["month"].unique())

    # ---- old data: the calendar and the counters --------------------------
    sessions = None                            # (old) only days with prices exist
    if SESSIONS_FILE is not None:
        sessions = load_sessions()
    if SETTLE_AT_EXPIRY and (sessions is None or DEFICIT_UNIT != "dollars"):
        raise ValueError("SETTLE_AT_EXPIRY needs SESSIONS_FILE and DEFICIT_UNIT 'dollars'")
    positions = []                             # the position at the end of every day (POSITIONS_FILE)
    credit_rejections.clear()                  # empty the lists of an earlier run
    mid_rejections.clear()
    checks_seen = 0                            # checks with prices on the day we are in
    counts = {"blank_checks": 0,               # scheduled checks without any put price
              "days_without_prices": 0,        # trading days without any put price
              "of_which_position_held": 0,
              "checks_with_position": 0,       # checks with prices at which a position was held
              "sold_put_missing": 0,           # of these: the sold put had no price
              "bought_put_missing": 0,         # of these: the bought put had no price and was not valued at 0
              "bought_put_at_zero": 0,         # of these: the bought put had no price and was valued at 0
              "valued_at_mid_only": 0,         # of these: prices but no delta, nothing traded
              "broken_quote_held": 0,          # of these: a broken quote, nothing decided
              "delta_with_index": 0,           # of these: the index stood in for a missing forward
              "exits_with_index": 0,           # exits decided with such a delta
              "openings_blocked_broken": 0,    # an opening refused because of a broken quote
              "credit_rejected": 0,            # spreads refused because of their credit (rule 1)
              "mid_rejected": 0,               # spreads refused only because of their value at mid (rule 1)
              "openings_blocked_no_vol30": 0,  # checks without a position and without a 30-day volatility
              "openings_with_replaced_vol30": 0,   # openings with the nearest expiry instead of 30 days
              "positions_opened": 0,           # all positions, also one still open at the end
              "settled": 0}                    # positions settled with the index close
    counts_before = dict(counts)               # the counters at the end of the day before (a copy)

    # ---- the state: what we remember from one snapshot to the next -------
    # It lives OUTSIDE the month loop, so a position open at the end of one
    # month is simply carried into the next.

    position = None                            # None = no open position
    deficit = 0.0                              # L, the loss still to recover (index points)
    trades = []                                # finished trades go in here
    flat_snapshots = 0                         # snapshots where nothing could be opened

    # for the daily equity curve (all in dollars)
    days = []                                  # one dictionary per trading day goes in
    current_date = None                        # the day we are in, text like "2020-03-12"
    previous_date = None                       # the last day that was finished
    realised = 0.0                             # P&L of all closed trades so far
    interest_total = 0.0                       # all T-bill interest so far
    margin_held = 0.0                          # margin at the end of the previous day
    # the capital in T-bills since the end of the previous day (dollars). It stays
    # CAPITAL with CAPITAL_MODE "fixed"; with "reinvest" it is updated at the end
    # of every day (see "carry the numbers over" below)
    interest_capital = CAPITAL

    # PAUSE_AFTER_LOSSES (the circuit breaker): how many loss exits in a row so
    # far, and the day on which no new position may be opened any more (text
    # "YYYY-MM-DD", or None). Only used when PAUSE_AFTER_LOSSES is set.
    losses_in_a_row = 0
    pause_date = None
    paused_snapshots = 0                       # snapshots where an entry was held back by the pause
    late_entries_held = 0                      # NO_ENTRY_AFTER_CLOSE: entries held back at the after-close snapshot
    exits_held_hours = 0                       # TRADE_FROM: snapshots outside the trading hours where an exit was due
    entries_held_hours = 0                     # TRADE_FROM: snapshots outside the trading hours with no position

    for month in months:

        greeks = read_month(month)

        # for every day of this month: the time of the stock close
        day_times = end_of_day_times(greeks)

        # this month's rows of the ATM table
        atm_month = atm[atm["month"] == month]

        # Put the ATM rows into a dictionary: snapshot time -> its rows.
        # groupby splits the table into one small table per snapshot.
        atm_by_time = {}
        for when, rows in atm_month.groupby("quote_datetime"):
            atm_by_time[when] = rows

        # Go through the month one snapshot at a time. groupby sorts the times,
        # and because they are text like "2021-06-08 10:00:00" the sorted order
        # is also the order in time.
        # (old data: snapshots_of_month also lists the days without prices; by default it is
        # the same groupby as before)
        for when, puts_now in snapshots_of_month(greeks, month, sessions):

            # ---- 0. a new day? then first finish the previous one ---------

            today = when[:10]                  # the date part of the snapshot time

            if current_date is not None and today != current_date:

                # old data: settle a position on the last trading day of its options
                was_open = position is not None
                position, deficit, realised = settle_if_due(position, current_date, sessions,
                                                            deficit, realised, trades)
                if was_open and position is None:
                    counts["settled"] = counts["settled"] + 1

                # the snapshots of current_date are all done: write its row
                row = finish_day(current_date, previous_date, position,
                                 realised, interest_total, margin_held,
                                 deficit, rates, interest_capital)
                if sessions is not None:       # old data: more columns for the day
                    counts["blank_checks"] = counts["blank_checks"] + sessions[current_date]["checks"] - checks_seen
                    counts["credit_rejected"] = len(credit_rejections)
                    counts["mid_rejected"] = len(mid_rejections)
                    add_old_data_columns(row, position, current_date, sessions, positions, counts, counts_before)
                    checks_seen = 0            # the next day begins
                days.append(row)

                # carry the numbers over to the next day
                interest_total = row["interest_total"]
                margin_held = row["margin"]
                previous_date = current_date

                # CAPITAL_MODE "reinvest": the next day's interest is earned on C
                # at the end of this day, C = CAPITAL + closed trades + interest
                if CAPITAL_MODE == "reinvest":
                    interest_capital = CAPITAL + realised + interest_total

            current_date = today

            # ---- 0a. old data: a trading day without any price -----------
            # Nothing is traded, the position keeps its last value. The day does not count as
            # a check for the broken-quote rule: "continue" goes on before puts_before changes.
            if puts_now is None:
                counts["days_without_prices"] = counts["days_without_prices"] + 1
                if position is not None:
                    counts["of_which_position_held"] = counts["of_which_position_held"] + 1
                continue
            checks_seen = checks_seen + 1      # (only used with SESSIONS_FILE)

            # ---- 0b. the end of the day (the stock-close rule) -----------

            time_now = when[11:]               # the time part, e.g. "16:00:00"

            # the time of today's stock close, e.g. "16:00:00"
            close_time = day_times[today]

            # The stock-close rule: at the stock close no decision is taken. "continue" jumps
            # straight to the next snapshot: no exit test, no new position.
            if SKIP_CLOSE_SNAPSHOT and time_now == close_time:
                close_snapshots_skipped = close_snapshots_skipped + 1
                continue

            # ---- 0c. the trading hours (TRADE_FROM, TRADE_UNTIL) ---------

            # Is this snapshot inside the trading hours? The times are text like
            # "09:45:00", and text of this form sorts in the order of time, so
            # "<" means "earlier than" and ">" means "later than".
            trading_open = True
            if TRADE_FROM is not None:
                if time_now < TRADE_FROM:                  # too early, e.g. 09:45
                    trading_open = False
                if time_now > TRADE_UNTIL[close_time]:     # too late, e.g. 16:15
                    trading_open = False

            # the broken-quote status of every option tested at this snapshot,
            # (root, expiration, strike) -> True / False, for the next snapshot
            status_now = {}

            # ---- 1. if we hold a position, test the exits ----------------

            if position is not None:

                short_leg = find_leg(puts_now, position, position["strike_short"])
                long_leg = find_leg(puts_now, position, position["strike_long"])

                # old data (MID_WITHOUT_DELTA): a delta is missing, but do both puts have a price?
                counts["checks_with_position"] = counts["checks_with_position"] + 1
                only_prices = False
                if MID_WITHOUT_DELTA and (short_leg is None or long_leg is None):
                    short_mid = find_mid(puts_now, position, position["strike_short"])
                    long_mid = find_mid(puts_now, position, position["strike_long"])
                    # the bought put's latest mid, see below. With REVIEW_RULES a put that has a
                    # delta waits for the broken-quote test
                    if long_mid is not None and (long_leg is None or not REVIEW_RULES):
                        position["last_long_mid"] = long_mid
                    if short_mid is not None and long_mid is not None:
                        only_prices = True

                # LONG_LEG_MISSING "worthless_if_cheap": remember the bought put's
                # latest quoted mid (index points), whenever it has a quote here.
                # (A choice: any quote counts, also one the broken-quote test calls broken.
                # With REVIEW_RULES only an unbroken one counts: then this is done after the test.)
                if LONG_LEG_MISSING == "worthless_if_cheap" and long_leg is not None and not REVIEW_RULES:
                    position["last_long_mid"] = long_leg["mid"]

                # Should a bought put without a quote be valued at 0 here?
                #   "worthless":          yes, always
                #   "worthless_if_cheap": only if its last quoted mid was at most
                #                         LONG_LEG_ZERO_MAX_MID; otherwise wait
                #   "wait":               never
                value_long_at_zero = False
                if long_leg is None and short_leg is not None and not only_prices:
                    if LONG_LEG_MISSING == "worthless":
                        value_long_at_zero = True
                    elif LONG_LEG_MISSING == "worthless_if_cheap":
                        if position["last_long_mid"] <= LONG_LEG_ZERO_MAX_MID:
                            value_long_at_zero = True
                        else:
                            # it had a real price: no decision here, as for any missing leg
                            long_missing_not_cheap = long_missing_not_cheap + 1

                # SAFETY_NET: on or after the gamma exit day a bought put without a
                # quote is valued at 0 anyway, so the gamma exit can close the
                # position instead of waiting forever (dte: whole calendar days)
                if (SAFETY_NET and not value_long_at_zero and long_leg is None and not only_prices
                        and short_leg is not None and short_leg["dte"] <= position["exit_days"]):
                    value_long_at_zero = True
                    safety_net_used = safety_net_used + 1

                # a vanished bought put valued at 0: the snapshot is used as usual
                # (written to MISSING_FILE, marked)
                if value_long_at_zero:
                    long_leg = worthless_leg(position, short_leg)
                    long_valued_at_zero = long_valued_at_zero + 1
                    counts["bought_put_at_zero"] = counts["bought_put_at_zero"] + 1
                    missing_rows.append({"when": when,
                                         "root": position["root"],
                                         "expiration": position["expiration"],
                                         "strike_short": position["strike_short"],
                                         "strike_long": position["strike_long"],
                                         "short_missing": False,
                                         "long_missing": True,
                                         "long_valued_at_zero": True})

                if short_leg is None or long_leg is None:
                    # a leg is not quoted here: skip the tests, try next snapshot
                    position["skipped"] = position["skipped"] + 1
                    # write down when and which leg (the file MISSING_FILE), so
                    # that the cause can be looked up later (added with the data rebuild;
                    # the script that did it was removed on 2026-10-29)
                    missing_rows.append({"when": when,
                                         "root": position["root"],
                                         "expiration": position["expiration"],
                                         "strike_short": position["strike_short"],
                                         "strike_long": position["strike_long"],
                                         "short_missing": short_leg is None,
                                         "long_missing": long_leg is None})

                    # QUOTE_LOOKBACK "two": test the leg that is still quoted, only
                    # so that its status is known at the next snapshot (nothing is
                    # decided here, and nothing is written to QUOTES_FILE)
                    leg_is_broken = False      # old data: is the put that has a delta broken here?
                    if QUOTE_LOOKBACK == "two" and QUOTE_RULE != "off":
                        legs_here = [(position["strike_short"], short_leg),
                                     (position["strike_long"], long_leg)]
                        for strike, leg in legs_here:
                            if leg is not None:
                                compare = quote_to_compare(position, strike, puts_before,
                                                           puts_before2, status_before)
                                broken, _, _ = test_quote(leg, compare)   # "_": a value we do not need
                                status_now[(position["root"], position["expiration"], strike)] = broken
                                if broken:
                                    leg_is_broken = True
                                elif REVIEW_RULES and strike == position["strike_long"]:
                                    position["last_long_mid"] = leg["mid"]     # an unbroken price of the bought put

                    # old data: value the position at mid if both puts have a price,
                    # otherwise remember why it has no value here. (REVIEW_RULES: not if the
                    # put that has a delta is broken, see leg_is_broken above)
                    if only_prices and not (REVIEW_RULES and leg_is_broken):
                        position["mark"] = position["n_spreads"] * (short_mid - long_mid)
                        position["marked_at"] = when
                        counts["valued_at_mid_only"] = counts["valued_at_mid_only"] + 1
                    elif sessions is not None:
                        position["why_at"] = when      # the check the reason belongs to
                        if only_prices:
                            position["why_missing"] = "broken quote"
                            counts["broken_quote_held"] = counts["broken_quote_held"] + 1
                        elif find_mid(puts_now, position, position["strike_short"]) is None:
                            position["why_missing"] = "sold put"
                            counts["sold_put_missing"] = counts["sold_put_missing"] + 1
                        else:
                            position["why_missing"] = "bought put"
                            counts["bought_put_missing"] = counts["bought_put_missing"] + 1
                else:
                    # ---- 1a. the broken-quote test (QUOTE_RULE) ------
                    reason = None
                    broken_now = False
                    if QUOTE_RULE != "off":
                        # the quotes of the same two options to compare with: the
                        # previous snapshot used (QUOTE_LOOKBACK "one"), or with
                        # one more step back (QUOTE_LOOKBACK "two")
                        short_before = quote_to_compare(position, position["strike_short"],
                                                        puts_before, puts_before2, status_before)
                        long_before = quote_to_compare(position, position["strike_long"],
                                                       puts_before, puts_before2, status_before)

                        broken_s, jump_s, ratio_s = test_quote(short_leg, short_before)
                        broken_l, jump_l, ratio_l = test_quote(long_leg, long_before)
                        broken_now = broken_s or broken_l

                        # remember the status of both, for the next snapshot
                        status_now[(position["root"], position["expiration"], position["strike_short"])] = broken_s
                        status_now[(position["root"], position["expiration"], position["strike_long"])] = broken_l

                        # old data (REVIEW_RULES): an unbroken price of the bought put (not the 0 of
                        # a put that has disappeared)
                        if REVIEW_RULES and not broken_l and not value_long_at_zero:
                            position["last_long_mid"] = long_leg["mid"]

                    if QUOTE_RULE == "on" and broken_now:
                        # treated like a missing quote: no new mark, no exit test
                        position["skipped_broken"] = position["skipped_broken"] + 1
                        held_broken = held_broken + 1
                        counts["broken_quote_held"] = counts["broken_quote_held"] + 1
                        if sessions is not None:               # old data: why this check gave no value
                            position["why_missing"] = "broken quote"
                            position["why_at"] = when
                    else:
                        # remember what it would cost to close at mid right now,
                        # for the daily equity curve (n spreads)
                        position["mark"] = position["n_spreads"] * (short_leg["mid"] - long_leg["mid"])

                        if sessions is not None:               # old data: when it was valued, and its delta
                            position["marked_at"] = when
                            delta_here = spread_delta(short_leg["delta"], long_leg["delta"], position["n_spreads"])
                            position["portfolio_delta"] = (MULTIPLIER * delta_here * short_leg["spot"]
                                                           / capital_of(position))

                        reason = check_exit(position, short_leg, long_leg)

                        # outside the trading hours nothing is closed: count it and
                        # keep the position (None: no exit)
                        if reason is not None and not trading_open:
                            exits_held_hours = exits_held_hours + 1
                            reason = None

                        # old data: count the checks and exits whose delta used the index.
                        # Both puts have the same expiry, so looking at the sold put is enough.
                        if READ_DELTA_SOURCE and short_leg["delta_source"] == "index":
                            counts["delta_with_index"] = counts["delta_with_index"] + 1
                            if reason is not None:
                                counts["exits_with_index"] = counts["exits_with_index"] + 1

                    if QUOTE_RULE != "off":
                        # what happened here: "skipped (broken)", an exit reason, or "" (held)
                        action = ""
                        if QUOTE_RULE == "on" and broken_now:
                            action = "skipped (broken)"
                        elif reason is not None:
                            action = reason
                        quote_rows.append(quote_record(when, "held", "short", short_leg, short_before,
                                                       jump_s, ratio_s, action))
                        quote_rows.append(quote_record(when, "held", "long", long_leg, long_before,
                                                       jump_l, ratio_l, action))

                    if reason is not None:
                        trade = close_position(position, when, short_leg,
                                               long_leg, reason)

                        # update the deficit, depending on RECOVERY_MODE,
                        # in index points (old) or in dollars (DEFICIT_UNIT)
                        if DEFICIT_UNIT == "points":
                            deficit = update_deficit(deficit, trade["pnl"])
                        elif DEFICIT_UNIT == "points_per_pair":
                            # P&L per two spreads: pnl (points of n spreads) * 2 / n
                            pnl_per_pair = trade["pnl"] * 2 / trade["n_spreads"]
                            deficit = update_deficit(deficit, pnl_per_pair)
                        else:
                            deficit = update_deficit(deficit, trade["pnl_dollars"])

                        trade["deficit_after"] = deficit

                        # the trade's P&L is now realised (dollars)
                        realised = realised + trade["pnl_dollars"]

                        # the circuit breaker: count the loss exits in a row; a
                        # profit or gamma exit resets the count. From the
                        # PAUSE_AFTER_LOSSES-th loss in a row on, no new position
                        # for the rest of today.
                        if reason == "loss":
                            losses_in_a_row = losses_in_a_row + 1
                        else:
                            losses_in_a_row = 0
                        if PAUSE_AFTER_LOSSES is not None and losses_in_a_row >= PAUSE_AFTER_LOSSES:
                            pause_date = today

                        trades.append(trade)
                        position = None        # now flat, so we roll below

            # ---- 2. if we hold nothing, open a position ------------------
            # This also runs right after a close, so the roll happens at the
            # SAME snapshot (a choice, see backtest_design.md). The new position
            # is first tested at the NEXT snapshot.

            if position is None:

                # the circuit breaker (PAUSE_AFTER_LOSSES): no new position on the
                # day of the pause; the next day opens as usual
                paused_now = PAUSE_AFTER_LOSSES is not None and pause_date == today
                if paused_now:
                    paused_snapshots = paused_snapshots + 1

                # NO_ENTRY_AFTER_CLOSE: no new position at the snapshot after the
                # stock close. close_time is "16:00:00" (or "13:00:00"); its first
                # three letters ("16:") + "15:00" give that snapshot, "16:15:00".
                after_close_time = close_time[:3] + "15:00"
                late_now = NO_ENTRY_AFTER_CLOSE and time_now == after_close_time
                if late_now:
                    late_entries_held = late_entries_held + 1
                    paused_now = True                  # handled like a pause: no entry here

                # the trading hours: nothing is opened outside them
                if not trading_open:
                    entries_held_hours = entries_held_hours + 1
                    paused_now = True                  # handled like a pause: no entry here

                if not paused_now and when in atm_by_time:   # no pause, and ATM data at this time?

                    atm_now = atm_by_time[when]

                    # the stress flag at this snapshot. Until 2026-12-08 it was
                    # worked out only after a position was opened (it changed
                    # nothing); now before, because STRESS_MIN_DAYS can use it.
                    # The numbers are the same either way.
                    vol_now = thirty_day_vol(atm_now)
                    threshold = stress_threshold(when[:10], vol_dates, vol_values)

                    # if either number is missing we cannot judge: None (empty)
                    if np.isnan(vol_now) or np.isnan(threshold):
                        stress_now = None
                    else:
                        stress_now = bool(vol_now > threshold)

                    # the capital this entry is sized on: CAPITAL, or with
                    # CAPITAL_MODE "reinvest" CAPITAL + closed trades + interest
                    # up to the end of the day before (today's interest is only
                    # added when the day is finished)
                    capital_now = CAPITAL
                    if CAPITAL_MODE == "reinvest":
                        capital_now = CAPITAL + realised + interest_total

                    # old data (VOL30_MAX_GAP): without a 30-day volatility nothing is opened
                    if VOL30_MAX_GAP is not None and np.isnan(vol_now):
                        counts["openings_blocked_no_vol30"] = counts["openings_blocked_no_vol30"] + 1
                    else:
                        position = open_position(when, atm_now, puts_now, deficit,
                                                 capital_now, stress_now)

                    # LONG_LEG_MISSING "worthless_if_cheap": the bought put's mid at
                    # entry is its first "last quote". find_leg cannot fail here:
                    # build_spread only uses puts with a mid and a delta.
                    if position is not None and LONG_LEG_MISSING == "worthless_if_cheap":
                        entry_long = find_leg(puts_now, position, position["strike_long"])
                        position["last_long_mid"] = entry_long["mid"]

                    # the broken-quote test on the two legs we would open
                    if position is not None and QUOTE_RULE != "off":
                        short_leg = find_leg(puts_now, position, position["strike_short"])
                        long_leg = find_leg(puts_now, position, position["strike_long"])

                        # the quotes to compare with, as for a held position above
                        short_before = quote_to_compare(position, position["strike_short"],
                                                        puts_before, puts_before2, status_before, for_opening=True)
                        long_before = quote_to_compare(position, position["strike_long"],
                                                       puts_before, puts_before2, status_before, for_opening=True)

                        broken_s, jump_s, ratio_s = test_quote(short_leg, short_before)
                        broken_l, jump_l, ratio_l = test_quote(long_leg, long_before)
                        broken_now = broken_s or broken_l

                        # remember the status of both, for the next snapshot
                        status_now[(position["root"], position["expiration"], position["strike_short"])] = broken_s
                        status_now[(position["root"], position["expiration"], position["strike_long"])] = broken_l

                        action = "opened"
                        if QUOTE_RULE == "on" and broken_now:
                            action = "not opened (broken)"
                        quote_rows.append(quote_record(when, "entry", "short", short_leg, short_before,
                                                       jump_s, ratio_s, action))
                        quote_rows.append(quote_record(when, "entry", "long", long_leg, long_before,
                                                       jump_l, ratio_l, action))

                        if QUOTE_RULE == "on" and broken_now:
                            # do not open on a broken quote: try again at the next snapshot
                            position = None
                            entries_refused = entries_refused + 1
                            counts["openings_blocked_broken"] = counts["openings_blocked_broken"] + 1

                    if position is not None:
                        # record the stress flag at entry (worked out above). Only
                        # reported, unless STRESS_MIN_DAYS is set (then it chose
                        # the shortest allowed expiry; decided 2026-10-08 /
                        # 2026-12-08).
                        position["vol30_entry"] = vol_now
                        position["stress_threshold"] = threshold
                        position["stress"] = stress_now

                        # old data: the fields that the new rules need
                        if sessions is not None:
                            position["marked_at"] = when       # the entry mark is a valid value
                            position["why_missing"] = ""       # no reason yet
                            position["why_at"] = ""
                            counts["positions_opened"] = counts["positions_opened"] + 1
                            position["portfolio_delta"] = position["capital_delta0"]
                            position["last_trading_day"] = last_trading_day(position["root"],
                                                                            position["expiration"], sessions)
                            position["vol30_replaced"] = vol30_is_replaced(atm_now)
                            if position["vol30_replaced"]:
                                counts["openings_with_replaced_vol30"] = counts["openings_with_replaced_vol30"] + 1
                        if READ_DELTA_SOURCE:                  # never open with a delta made with the index
                            opened_leg = find_leg(puts_now, position, position["strike_short"])
                            if opened_leg["delta_source"] != "forward":
                                raise RuntimeError("opened without a forward at " + when)

                if position is None:
                    flat_snapshots = flat_snapshots + 1

            # this snapshot was used: it is the "previous snapshot" for the next
            # one (the stock-close snapshot never gets here, see the stock-close rule above)
            puts_before2 = puts_before         # one step further back (QUOTE_LOOKBACK "two")
            puts_before = puts_now
            status_before = status_now         # the broken-quote status of this snapshot

    # the very last day has no "next day" to trigger its row, so finish it here
    if current_date is not None:
        was_open = position is not None
        position, deficit, realised = settle_if_due(position, current_date, sessions,       # old data
                                                    deficit, realised, trades)
        if was_open and position is None:
            counts["settled"] = counts["settled"] + 1
        row = finish_day(current_date, previous_date, position, realised,
                         interest_total, margin_held, deficit, rates, interest_capital)
        if sessions is not None:               # old data: more columns for the day
            counts["blank_checks"] = counts["blank_checks"] + sessions[current_date]["checks"] - checks_seen
            counts["credit_rejected"] = len(credit_rejections)
            counts["mid_rejected"] = len(mid_rejections)
            add_old_data_columns(row, position, current_date, sessions, positions, counts, counts_before)
        days.append(row)

    # old data: the daily positions (for the crash curve) and the counters
    if sessions is not None:
        pd.DataFrame(positions).to_csv(POSITIONS_FILE, index=False)
        pd.DataFrame([counts]).to_csv(COUNTS_FILE, index=False)    # a table with one row

    # ---- the equity curve --------------------------------------------------

    equity = pd.DataFrame(days)                # one row per trading day

    # The P&L made on each day: today's total minus yesterday's.
    # .shift(1) moves a column down one row, so each row sees yesterday's value.
    equity["pnl_day"] = equity["total_pnl"] - equity["total_pnl"].shift(1)

    # the first day has no yesterday (nan): its P&L is simply its total
    equity["pnl_day"] = equity["pnl_day"].fillna(equity["total_pnl"].iloc[0])

    # labels to group by: the year (2020) and the quarter ("2020-Q1").
    # pd.to_datetime turns the date text into real dates; .dt.year and
    # .dt.quarter then read off the year and the quarter (1 to 4).
    dates = pd.to_datetime(equity["date"])
    equity["year"] = dates.dt.year.astype(str)                 # astype(str) = as text
    equity["quarter"] = equity["year"] + "-Q" + dates.dt.quarter.astype(str)

    equity.to_csv(EQUITY_FILE, index=False)

    # return on margin per quarter and per year (see period_returns)
    quarters = period_returns(equity, "quarter")
    years_table = period_returns(equity, "year")

    quarters.to_csv(QUARTERS_FILE, index=False)

    # ---- the trades --------------------------------------------------------

    # a list of dictionaries becomes a table: one row per trade
    table = pd.DataFrame(trades)

    # index=False: do not write pandas' row numbers into the file
    table.to_csv(TRADES_FILE, index=False)

    print()
    print("saved", len(equity), "days to", EQUITY_FILE)

    last = equity.iloc[-1]                     # the last row (-1 = last)

    print()
    print("total P&L (dollars):     ", round(last["total_pnl"], 2))
    print("  of which closed trades:", round(last["realised"], 2))
    print("  open position at end:  ", round(last["unrealised"], 2))
    print("  T-bill interest:       ", round(last["interest_total"], 2))

    # The period return uses the starting account value for reinvested capital.
    print()
    print("saved", len(quarters), "quarters to", QUARTERS_FILE)
    print("return per calendar year:")
    for _, y in years_table.iterrows():       # one row per year
        print("  ", y["period"], " ", round(y["return"] * 100, 1), "%   P&L",
              round(y["pnl"]), "$   average margin", round(y["mean_margin"]))

    # whole sample: total P&L / average margin / number of years.
    # A year has about 252 trading days.
    number_of_years = len(equity) / 252.0
    if SIZING == "two_spreads":
        per_year = last["total_pnl"] / equity["margin"].mean() / number_of_years
    elif CAPITAL_MODE == "reinvest":
        # reinvesting: the average growth a year, compounded,
        # (value at the end / CAPITAL) ** (1 / years) - 1
        end_value = CAPITAL + last["total_pnl"]
        per_year = (end_value / CAPITAL) ** (1.0 / number_of_years) - 1.0
    else:
        # a book of a fixed capital: total P&L / capital / years (not compounded)
        per_year = last["total_pnl"] / CAPITAL / number_of_years

    q = quarters["return"]                     # a short name for the column

    print()
    print("whole sample, per year:", round(per_year * 100, 2), "%")
    print("quarters:", len(q), "  negative:", int((q < 0).sum()),
          "  median:", round(q.median() * 100, 1), "%",
          "  worst:", round(q.min() * 100, 1), "%",
          "  best:", round(q.max() * 100, 1), "%")

    # volatility per year from the quarterly returns: there are 4 quarters in a
    # year, so multiply the quarterly standard deviation by sqrt(4) = 2
    print("volatility per year (from quarters):", round(q.std() * 2 * 100, 1), "%")

    # The largest dollar loss and the largest percentage loss can occur on
    # different days. Include the initial balance as a possible peak.
    if CAPITAL_MODE == "reinvest":
        print("maximum drawdown (% of peak account value):",
              100 * maximum_drawdown(equity["total_pnl"], CAPITAL))
    else:
        peak = equity["total_pnl"].cummax()   # highest cumulative profit to date
        print("largest dollar drawdown:", (equity["total_pnl"] - peak).min())

    # ---- worst day ---------------------------------------------------------
    # one day's P&L divided by the margin held since the day before
    day_return = equity["pnl_day"] / equity["margin"].shift(1)
    if SIZING != "two_spreads":
        day_return = equity["pnl_day"] / CAPITAL   # a book of a fixed capital
    if SIZING != "two_spreads" and CAPITAL_MODE == "reinvest":
        # reinvesting: one day's P&L / the book's value at the end of the day
        # before. .shift(1) gives each row yesterday's total P&L; the first day
        # has none (nan), .fillna(0.0) puts 0 there, so its value is CAPITAL.
        total_before = equity["total_pnl"].shift(1).fillna(0.0)
        day_return = equity["pnl_day"] / (CAPITAL + total_before)
    worst_row = day_return.idxmin()
    print("worst day:", equity.loc[worst_row, "date"], round(day_return.min() * 100, 1),
          "% (daily return)")

    print()
    print("saved", len(table), "trades to", TRADES_FILE)
    print("snapshots without a position:", flat_snapshots)
    print("close snapshots skipped (stock-close rule):", close_snapshots_skipped)

    # the held snapshots with a missing leg (one dictionary per snapshot)
    missing_table = pd.DataFrame(missing_rows)
    missing_table.to_csv(MISSING_FILE, index=False)
    print("held snapshots with a leg missing:", len(missing_rows), "| saved to", MISSING_FILE)
    print("  of which the bought put valued at 0 (LONG_LEG_MISSING):", long_valued_at_zero)
    if LONG_LEG_MISSING == "worthless_if_cheap":
        print("  of which waited, bought put without a quote but last mid above",
              LONG_LEG_ZERO_MAX_MID, ":", long_missing_not_cheap)
    if SAFETY_NET:
        print("  safety net: a missing bought put valued at 0 on or after the gamma exit day:",
              safety_net_used)
    if PAUSE_AFTER_LOSSES is not None:
        print("circuit breaker: snapshots without an entry because of a pause after",
              PAUSE_AFTER_LOSSES, "or more loss exits in a row:", paused_snapshots)
    if NO_ENTRY_AFTER_CLOSE:
        print("no entry after the close: entries held back at the 16:15 / 13:15 snapshot:",
              late_entries_held)
    if TRADE_FROM is not None:
        print("trading hours from", TRADE_FROM, "until", TRADE_UNTIL, "(by the stock close):")
        print("   snapshots outside them where an exit was due and waited:", exits_held_hours)
        print("   snapshots outside them with no position:", entries_held_hours)

    if QUOTE_RULE != "off":
        # quote_rows is a list of dictionaries (one per leg and snapshot);
        # pd.DataFrame turns it into a table, one dictionary per row
        quote_table = pd.DataFrame(quote_rows)
        # index=False: do not write pandas' row numbers into the file
        quote_table.to_csv(QUOTES_FILE, index=False)
        print("quote rule", QUOTE_RULE, "| limits:", BROKEN_VOL_JUMP, BROKEN_WIDTH_RATIO,
              "| rows saved to", QUOTES_FILE, ":", len(quote_rows),
              "| held snapshots skipped:", held_broken, "| entries refused:", entries_refused)

    print("position open at the end:", position is not None)

    if len(table) == 0:
        return

    print()
    print("trades by exit reason:")
    # value_counts() counts how often each reason appears
    counts = table["reason"].value_counts()
    for reason in counts.index:
        print("  ", reason, counts[reason])

    print()
    print("total pnl (index points):", round(table["pnl"].sum(), 2))
    print("deficit at the end:", round(deficit, 2), DEFICIT_UNIT)


# The runner applies all settings before calling main().
if __name__ == "__main__":
    raise SystemExit("Use run_spot.py to choose a period and execution assumption.")
