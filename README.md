# Alprime’s put spread strategy on the S&P 500

We sell a put on the S&P 500 and buy a put with a lower strike and the same expiry.
We choose the number of spreads so that the portfolio delta at entry is close to 0.3.
We close the position when the delta reaches 0.40 or 0.20, or when half the initial
time to expiry has elapsed.

For my master’s thesis in collaboration with Alprime Capital in Zurich, I compared the strategy with
the S&P 500 with dividends reinvested. The quotes give us the bid and ask for each
put. They do not tell us at which price we could have traded. I therefore ran each
backtest twice. In the first run we trade at the midpoint. In the second we pay
a quarter of the quoted half-spread on each purchase and sale.

[Download the Excel workbook](Backtests/Files_for_Alprime/Alprime_Strategy.xlsx?raw=true)
with the daily returns, the figures and the values used to draw them.

| Period | Option data | When we can trade, New York time |
|---|---|---|
| 2 January 2003 to 30 December 2011 | Cobweb | Once a day at the closing observation |
| 3 January 2012 to 31 December 2019 | Cboe | Every 15 minutes from 10:00 to 15:45 |
| 2 January 2020 to 14 August 2026 | Cboe | Every 15 minutes from 10:00 to 15:45 |
| 4 January 2010 to 31 December 2012 | optionsDX | Every 30 minutes from 10:00 to 15:30 |

Each period starts with $10 million and no open position. On early closing days the
last intraday trade is at 12:45 for Cboe and 12:30 for optionsDX. The optionsDX
period overlaps the other periods. In the thesis we compare its first two years
with the last two years of the Cobweb backtest.

## Choice of strikes

Let $S$ be the index level, $\tau$ the time to expiry in years and $\sigma$ the
implied volatility of the eligible put with strike closest to $S$. We sell the put
with strike closest to $S\exp(-\sigma\sqrt{\tau})$. We usually buy the put with
strike closest to this **unrounded** target less $0.0676S$. After a loss the width
can increase to $0.135S$. We use the forward inferred from put–call parity to
calculate the implied volatility and delta of each option.

We chose the final strike rule after seeing earlier results. None of the periods
is an out-of-sample test of this rule. The calculations also use the same day's
Treasury curve for morning quotes. We have not measured the effect of that timing.

## Code and data

The [data guide](Data/README.md) lists the inputs and the [code guide](Code/README.md)
gives the order of the calculations. The [checks](checks/README.md) show how to
reproduce the reported numbers and the tests in the appendix.
The [trading rules](Backtests/Alprime_Strategy/work/spot/backtest_spot.py)
are configured in [run_spot.py](Backtests/Alprime_Strategy/work/spot/run_spot.py).
The earlier scripts in `Code/` use a different strategy.

The [MIT licence](LICENSE) applies to the code. The option files, individual trades
and quote logs are excluded.

Arian Tahirukaj, *Mathematical Analysis of a Trading Strategy in Collaboration with Alprime Capital, Zurich*
