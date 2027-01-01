# Inputs for the backtests

The repository contains the programs and the combined results workbook.
Obtain the underlying data separately. New downloads can differ from the versions
used in the thesis.

| Directory under `Data/` | Input |
|---|---|
| `01_raw_options/` | [Cboe Option Quotes](https://datashop.cboe.com/option-quote-intervals) for SPX at 15-minute intervals, with underlying bid and ask, 3 January 2012 to 14 August 2026. One CSV per day. |
| `03_treasury_bills/` | [FRED](https://fred.stlouisfed.org/series/DGS3MO) series DGS1MO, DGS3MO, DGS6MO and DGS1 from December 2011 onwards, one CSV per series. |
| `07_index_close/` | `GSPC_daily.csv` from `checks/fetch_gspc.py`. |
| `08_vix/` | [Cboe VIX history](https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv), saved as `VIX_History.csv`. |
| `09_total_return/` | `SP500TR_daily.csv` and `SP500TR_daily_2002-2012.csv` from `checks/fetch_sp500tr.py` and `checks/fetch_sp500tr_2003.py`. Include the preceding close for the first return. |
| `11_optionsdx/raw/` | [optionsDX](https://www.optionsdx.com/product/spx-option-chain/) monthly 30-minute files for 2010 to 2012, named `spx_30x_YYYYMM.txt`. |
| `12_cobweb/raw/SPX/` | [Cobweb](https://cobwebscripts.com/data/toseodoptiondata.html) daily exports for the 2003 to 2012 sessions. The filename gives the following session's date. |

## Earlier years

Combine the four maturities from the [Treasury archives](https://home.treasury.gov/interest-rates-data-csv-archive)
in `03_treasury_bills/DGS_2002-12-31_to_2011-11-30.csv`, with columns
`observation_date,DGS1MO,DGS3MO,DGS6MO,DGS1` and yields in per cent.
Use the FRED three-month value of zero for 10, 18 and 24 December 2008.
Both historical importers expect the same file as `method/rates_before_project.csv`.

Both `method/` directories also require a local `sessions.csv` with one row per
trading day, in chronological order, including days on which option prices are missing.
Use ISO dates. For optionsDX use `date,close` with the stock close in New York time.
For Cobweb use `Date,Close,end,file_date` with the official index close, the option
close (16:15 or 13:15) and the next session's date. See `12_cobweb/method/cw_inputs.py`
for the calendar, rate and overlap checks. The historical validation scripts also use
the local import logs, including the dates of repeated chains.

## Generated files

Cboe cleaning writes `02_clean/` and pricing writes `04_greeks/`.
The calendar uses the observation times in `05_atm_vol.csv`.
The spot version uses `13_atm_vol_spot.csv` and `14_vol30_spot.csv`.
For each historical source the corresponding files are `atm_vol_spot.csv`
and `vol30_spot.csv` in its own directory. The original historical checks use
`clean/`, `greeks/` and `validation/` under each source. The wider strike window
used for the trading rules is prepared separately.

The [code guide](../Code/README.md) gives the order of the calculations.
Detailed quotes, positions and trades stay in a separate private directory.
