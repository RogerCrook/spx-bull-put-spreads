# Running the calculations

Use Python 3.13 and run the commands from the repository root. Install the packages
with `python -m pip install -r requirements.txt`. See the [data guide](../Data/README.md)
for the files needed before starting. The scripts use Windows paths. Set the private
working directory consistently in the scripts before running them on another computer.
Keep this directory outside the repository and cloud storage.

## Market data

1. For Cboe run `python -B Code/s01_stage1_extract_simple.py` and then
   `python -B Code/s07_stage2_greeks.py`. The latter uses `s03_rates.py`,
   `s04_forward.py`, `s05_volatility.py` and `s06_greeks.py`. Both stages skip
   completed months. Use empty output directories for a new data set.
2. Run `python -B Code/s08_atm_vol.py` for the Cboe calendar and index close check.
   This older volatility estimate supplies observation times only in the current backtest.
3. For the historical data, the source-specific importers are in
   [Cobweb](../Data/12_cobweb/method/) and [optionsDX](../Data/11_optionsdx/method/).
   Their original clean files are used for the historical data checks.
   For the backtest run `python -B Backtests/Later_exit/work/8_historical_trial/prepare.py`.
   This calls both importers with the upper put strike set to 1.50 times the index.
   It writes to a new temporary directory and runs no trading strategy.

The following commands use PowerShell. Each source has its own calendar and volatility history.

```powershell
$spot = "Backtests/Alprime_Strategy/work/spot"
python -B "$spot/prepare_historical.py" cobweb
python -B "$spot/prepare_historical.py" optionsdx
python -B "$spot/run_spot.py" calendar
python -B "$spot/make_volatility.py" extract cobweb 2003 2012
python -B "$spot/make_volatility.py" extract optionsdx 2010 2012
python -B "$spot/make_volatility.py" extract cboe 2012 2026
python -B "$spot/make_volatility.py" select cobweb
python -B "$spot/make_volatility.py" select optionsdx
python -B "$spot/make_volatility.py" select cboe
```

## Strategy and figures

The eight main runs use `exp`. The comparison in the last results table uses
`simple`. Both versions start with $10 million, reinvest profits and losses, and
apply the 60-day lower bound on maturity in stress. Each command starts a separate
process. The original price files and the local logs are needed to repeat the checks.

```powershell
foreach ($rule in "exp", "simple") {
    foreach ($fill in "mid", "f025") {
        python -B "$spot/run_spot.py" run $rule cobweb 2003-2011 $fill
        python -B "$spot/run_spot.py" run $rule optionsdx 2010-2012 $fill
        python -B "$spot/run_spot.py" run $rule cboe 2012-2019 $fill
        python -B "$spot/run_spot.py" run $rule cboe 2020-2026 $fill
    }
}
python -B "$spot/evaluate_spot.py"
python -B "$spot/report_spot.py" figures
python -B checks/alprime_spot_numbers.py
```

The report produces separate workbooks for Cboe, Cobweb and optionsDX.
The [combined workbook](../Backtests/Files_for_Alprime/Alprime_Strategy.xlsx)
also includes daily returns. The [workbook check](../checks/check_spot_workbook.py)
compares it with the saved runs.

## Earlier work

The volatility fit in `s08`, the series in `s09`, and the strategy and figures in
`s11` to `s14` belong to earlier work. The spot version selects the nearest eligible
put in `make_volatility.py`. Use `report_spot.py figures` for its reports.
Running `Backtests/shared/alprime_report.py` directly would write the earlier results
over the current reports.
