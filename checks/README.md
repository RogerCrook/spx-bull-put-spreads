# Checks for the thesis

Run the scripts from the repository root with Python 3.13. The boundary tests
need no market data. The remaining checks require the corresponding inputs or
saved runs described in the [data guide](../Data/README.md).

## Trading rules and results

| Script | What it checks |
|---|---|
| `check_spot_boundaries.py` | Artificial cases for the exit thresholds, order of exits, volatility interpolation, stress history, fills, deficit, broken quotes, last trading day, settlement and drawdown. |
| `alprime_spot_numbers.py` | The eight runs, direct costs, rule counts, strike comparison, drawdown dates, volatility series, stress observations and VIX correlations. Reads both strike versions and the summary produced by `evaluate_spot.py`. |
| [check_spot.py](../Backtests/Alprime_Strategy/work/spot/check_spot.py) | Use `exp all` as arguments. Checks the targets and other recorded decisions for completed positions and searches for missed exits in their usable quote pairs. A width that meets the credit condition may not be the first such width. This check alone cannot establish that it was. |
| `check_spot_atm_vol.py` | Nearest eligible put for June 2012, March 2020 and August 2024. Uses the local extraction cache to check the three conditions for rejected quotes. |
| `check_spot_second_calculation.py` | The separate calculation for 2003–2011, with arguments `exp mid` or `exp f025`. Uses previously priced puts and the historical daily calendar with the continuously compounded three-month rate in `Data/12_cobweb/strategy_inputs/daily.csv` (columns `date,rate`). |
| `check_spot_workbook.py` | Reconstructs interest, execution prices, realised and unrealised profit and loss and crash loss from the recorded contracts, sizes and quotes. Checks the daily account values and the nine numerical sheets of the combined workbook, including dates and empty windows. Compares delta to the saved daily series. |

## Market data

| Script | What it checks |
|---|---|
| `check_s_close.py`, `check_expiry_count.py`, `check_ohlc_zeros.py` | Index closes, available maturities and intervals with four zero trade prices. |
| `check_forward.py`, `check_forward_error.py` | Forward estimates by root and time of day, and signed differences by distance from the forward. |
| `check_iv_failures.py` | Missing implied volatilities by year and moneyness. Reads all 176 Cboe pricing files. |
| `check_quote_examples.py` | The two examples in the broken-quote rule, using the earlier quote logs. Prints counts only. |
| `check_spx_books.py` | Vertical spreads, convexity, parity intervals and matched 2012 quotes. |
| `check_spx_archives.py` | VIX reconstruction and date checks. The optional `--tables` mode takes the published comparison figures on standard input. |
| `check_spx_flags.py` | Month-end widths for contracts present on all three dates and dates with large discrepancies. |
| `fetch_gspc.py`, `fetch_sp500tr.py`, `fetch_sp500tr_2003.py` | Download the price and total return series. These scripts write files. |

The [earlier validation](../validation/README.md) covers the pricing functions and synthetic
markets. Its tests of the former trading rules apply to the earlier strategy.
The other historical scripts in this directory are retained for that work.
