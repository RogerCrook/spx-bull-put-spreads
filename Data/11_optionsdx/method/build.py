"""Build 2010-2012 SPX files with the project's own stage 1 and stage 2.

Example from Masterarbeit, with a fresh, local, non-synced temporary directory
    python -B Data/11_optionsdx/method/build.py . C:/Temp/dx_rebuild 2012 2011 2010
No existing processed month is overwritten. No strategy module is imported.
"""
import hashlib
import io
import os
from pathlib import Path
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor

# A few monthly workers are enough. Keep numerical libraries single-threaded.
for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[name] = "1"
import numpy as np
import pandas as pd

root = Path(sys.argv[1]).resolve()
tmp = Path(sys.argv[2]).resolve()
assert root not in tmp.parents and root != tmp and "iclouddrive" not in str(tmp).lower()
data = root / "Data"
source = data / "11_optionsdx" / "raw"
# The first run uses the staged reference files. Reruns use the installed copies.
ref = Path(__file__).resolve().parent
if not (ref / "sessions.csv").is_file():
    ref = tmp / "method"
sys.path.insert(0, str(root / "Code"))
import s01_stage1_extract_simple as cleaning
import s07_stage2_greeks as pricing

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def rates():
    # Keep the rates originally used for every project date. The extension
    # contains only earlier days, in the same percent units and tenors.
    earlier = pd.read_csv(ref / "rates_before_project.csv")
    assert earlier.observation_date.max() < "2011-12-01"
    folder = tmp / "rates"
    folder.mkdir(exist_ok=True)
    for name in pricing.rates.FILES:
        original = pd.read_csv(data / "03_treasury_bills" / (name+".csv"), na_values=".")
        full = pd.concat([earlier[["observation_date", name]], original], ignore_index=True)
        assert full.observation_date.is_unique and full.observation_date.is_monotonic_increasing
        full.to_csv(folder / (name+".csv"), index=False)
    # These are the unmodified project functions for compounding and holidays.
    pricing.rates.FOLDER = str(data / "03_treasury_bills")
    reference = pricing.rates.load_rates()
    pricing.rates.FOLDER = str(folder)
    expanded = pricing.rates.load_rates()
    assert reference.equals(expanded.loc[reference.index])

def expiry(label):
    """Return the series and project expiration, using date metadata alone."""
    x = pd.Timestamp(label)
    # The June quarterly switches labels mid-run. The two labels never
    # coexist in a snapshot. No other June 2010 quarter-end date is valid.
    if label == "2010-06-29":
        return "SPXQ", pd.Timestamp("2010-06-30")
    quarters = {"2010-03-31","2010-06-30","2010-09-30","2010-12-31",
                "2011-03-31","2011-06-30","2011-09-30","2011-12-30",
                "2012-03-30","2012-06-29","2012-09-28","2012-12-31","2013-03-28"}
    if label in quarters:
        return "SPXQ", x
    # The Thursday before the third Friday is the last monthly trading day.
    if x.weekday()==3 and 14 <= x.day <= 20:
        return "SPX", x + pd.Timedelta(days=2)
    if label in {"2010-08-04","2010-09-22"}:
        # Each appears on only one date. Neither is an identified expiry.
        # Never transplant these observations into another chain.
        return None, pd.NaT
    if label in {"2010-04-01","2010-12-23","2011-04-21","2012-04-05"}:
        return "SPXW", x  # Friday was a market holiday
    if x.weekday()==3 and label <= "2010-12-02":
        return "SPXW", x + pd.Timedelta(days=1)  # old AM weekly
    if x.weekday()==4 and label >= "2010-12-10":
        return "SPXW", x
    raise ValueError("Unexpected in-scope expiry label")

def inspect_times(b, month):
    # Dates come from an independent session list. Do not assume a shortened
    # vendor file is an early close or a missing session is a holiday.
    cal = pd.read_csv(ref / "sessions.csv", dtype=str)
    cal = cal[cal.date.str.startswith(month)].set_index("date").close
    close = b.QUOTE_DATE.map(cal)
    clock = b.QUOTE_READTIME.str[11:16]
    assert (b.QUOTE_READTIME.str[:10]==b.QUOTE_DATE).all()
    assert b.QUOTE_DATE.str.startswith(month).all()
    assert clock.str[3:5].isin(["00","30"]).all() and clock.between("09:30","16:00").all()
    assert b.groupby("QUOTE_READTIME").QUOTE_UNIXTIME.nunique().eq(1).all()
    assert b.groupby("QUOTE_READTIME").UNDERLYING_LAST.nunique().eq(1).all()
    assert not b.duplicated(["QUOTE_READTIME","EXPIRE_DATE","STRIKE"]).any()
    # Check the actual timestamp, including the ten-second opening offset.
    times = b.drop_duplicates("QUOTE_READTIME")
    real = pd.to_datetime(times.QUOTE_UNIXTIME,unit="s",utc=True).dt.tz_convert("America/New_York").dt.tz_localize(None)
    offset = (real - pd.to_datetime(times.QUOTE_READTIME)).dt.total_seconds()
    assert offset.eq(times.QUOTE_READTIME.str[11:16].eq("09:30").astype(int)*10).all()
    actual = dict(zip(times.QUOTE_READTIME,real))
    # Check vendor expiry epochs independently of the later normalisation.
    exp = b[["EXPIRE_DATE","EXPIRE_UNIX"]].drop_duplicates()
    epochs = pd.to_datetime(exp.EXPIRE_UNIX,unit="s",utc=True).dt.tz_convert("America/New_York")
    assert epochs.dt.strftime("%Y-%m-%d").eq(exp.EXPIRE_DATE).all()
    events = []
    for day in sorted(set(cal.index) | set(times.QUOTE_DATE)):
        end = cal.get(day)
        expected = set()
        if end:
            expected = set(pd.date_range(day+" 09:30",day+" "+end,freq="30min").strftime("%H:%M"))
        got = set(times.loc[times.QUOTE_DATE==day,"QUOTE_READTIME"].str[11:16])
        interior = {v for v in expected if "09:30"<v<end}
        events.append(dict(date=day,close=end,expected=len(expected),received=len(got),
            kept=len(expected & got),missing=len(expected-got),removed=len(got-expected),
            expected_interior=len(interior),kept_interior=len(interior & got),
            got_close=int(end in got),missing_times=" ".join(sorted(expected-got)),
            removed_times=" ".join(sorted(got-expected))))
    valid = close.notna() & (clock<=close)
    return b.loc[valid].copy(), actual, pd.DataFrame(events)

def save(frame, path):
    # A partial write never gets its final name. Check the header, final line
    # break and number of data lines before the atomic rename.
    partial = path.with_suffix(".part")
    assert not path.exists() and not partial.exists()
    frame.to_csv(partial,index=False)
    with partial.open("rb") as stream:
        lines = sum(chunk.count(b"\n") for chunk in iter(lambda:stream.read(4194304),b""))
        stream.seek(-1,2)
        assert stream.read()==b"\n" and lines==len(frame)+1
    partial.rename(path)

def month_build(month):
    infile = source / ("spx_30x_"+month.replace("-","")+".txt")
    filename = "spx_"+month+".csv"
    clean_file = tmp/"clean"/filename
    greek_file = tmp/"greeks"/filename
    # When resuming, only skip a month with its completed log and three
    # verified hashes. A partly written month must be rebuilt separately.
    marker = tmp/"log"/(month+".csv")
    if marker.exists():
        done = pd.read_csv(marker).iloc[0]
        assert done.month==month and done.raw_sha256==digest(infile)
        assert done.clean_sha256==digest(clean_file) and done.greeks_sha256==digest(greek_file)
        daylog = pd.read_csv(tmp/"log"/(month+"_days.csv"))
        assert daylog.kept.sum()==done.clean_snapshots
        return month,"already verified",len(daylog)
    assert not clean_file.exists() and not greek_file.exists()
    row = dict(month=month,raw_sha256=digest(infile))
    b = pd.read_csv(infile,skipinitialspace=True,low_memory=False,
                    usecols=[0,1,2,4,5,6,17,18,19,20,21])
    b.columns = b.columns.str.strip("[]")
    row["raw_strike_rows"] = len(b)
    b, actual, events = inspect_times(b,month)
    # Distinguish a missing timestamp from a timestamp whose entire option
    # book is blank. A blank book cannot survive the original bid/ask rules.
    fields = ["P_BID","P_ASK","C_BID","C_ASK"]
    numbers = b[fields].apply(pd.to_numeric,errors="coerce")
    blank = numbers.isna().all(axis=1).groupby(b.QUOTE_READTIME).all()
    empty = blank[blank].index.to_list()
    assert all(not str(v).strip() for v in b.loc[b.QUOTE_READTIME.isin(empty),fields].fillna("").to_numpy().ravel())
    events["empty_times"] = events.date.map(lambda day:" ".join(sorted(t[11:16] for t in empty if t.startswith(day))))
    for i,r in events.iterrows():
        slots = r.empty_times.split()
        events.loc[i,"kept"] -= len(slots)
        events.loc[i,"kept_interior"] -= sum("09:30"<v<r.close for v in slots)
        if r.close in slots:
            events.loc[i,"got_close"] = 0
    del numbers
    row["off_session_strike_rows"] = row["raw_strike_rows"] - len(b)
    assert np.isfinite(b.UNDERLYING_LAST).all() and (b.UNDERLYING_LAST>0).all()
    assert np.isfinite(b.STRIKE).all() and (b.STRIKE>0).all()
    # Normalisation adds zero to two days. Other labels cannot possibly
    # survive the project's 4-100 DTE filter. Let stage 1 apply the final cut.
    left = (pd.to_datetime(b.EXPIRE_DATE)-pd.to_datetime(b.QUOTE_DATE)).dt.days
    b = b.loc[left.between(cleaning.DTE_MIN-2,cleaning.DTE_MAX)].copy()
    lookup = {d:expiry(d) for d in b.EXPIRE_DATE.unique()}
    b["root"] = b.EXPIRE_DATE.map({k:v[0] for k,v in lookup.items()})
    b["expiration"] = b.EXPIRE_DATE.map({k:v[1] for k,v in lookup.items()})
    row["unresolved_strike_rows"] = int(b.root.isna().sum())
    row["june_label_strike_rows"] = int(b.EXPIRE_DATE.eq("2010-06-29").sum())
    b = b.dropna(subset=["root"]).copy()
    b["quote_datetime"] = b.QUOTE_READTIME.map(actual)
    assert not b.duplicated(["quote_datetime","expiration","STRIKE"]).any()
    # OptionsDX has a last index value only. Feed that value to both inputs
    # of the stage 1 average so the result is exactly UNDERLYING_LAST.
    b["underlying_bid"] = b.UNDERLYING_LAST
    b["underlying_ask"] = b.UNDERLYING_LAST
    common = ["quote_datetime","root","expiration","STRIKE","underlying_bid","underlying_ask"]
    sides = []
    for side in ("P","C"):
        x = b[common].rename(columns={"STRIKE":"strike"}).copy()
        x["option_type"] = side
        for field in ("bid","ask"):
            # A missing/non-numeric price cannot pass the ordinary book filter.
            x[field] = pd.to_numeric(b[side+"_"+field.upper()],errors="coerce")
        sides.append(x)
    # All rows are at or before the stock close. Stage 1's 13:15/16:15
    # substitution cannot fire. NaN ensures an accidental use fails the checks.
    stream = io.BytesIO()
    pd.concat(sides,ignore_index=True).to_csv(stream,index=False)
    stream.seek(0)
    clean = cleaning.clean_one_file(stream,close=np.nan)
    stream.close()
    del b,sides,x
    assert clean is not None and not clean.isna().any().any()
    order = ["quote_datetime","root","expiration","option_type","strike"]
    clean = clean.sort_values(order).reset_index(drop=True)
    assert not clean.duplicated(order).any() and clean.spot.equals(clean.spot_quote)
    assert clean.quote_datetime.nunique()==events.kept.sum()
    row["clean_rows"] = len(clean)
    row["clean_puts"] = int(clean.option_type.eq("P").sum())
    row["clean_calls"] = len(clean)-row["clean_puts"]
    row["clean_snapshots"] = clean.quote_datetime.nunique()
    row["regular"] = int(clean.root.eq("SPX").sum())
    row["weekly"] = int(clean.root.eq("SPXW").sum())
    row["quarterly"] = int(clean.root.eq("SPXQ").sum())
    save(clean,clean_file)
    # Exactly the same code that produced Data/04_greeks, using only
    # OptionsDX inputs for the parity forward and the option midpoints.
    pricing.rates.FOLDER = str(tmp/"rates")
    priced = pricing.process_one_month(clean_file, pricing.rates.load_rates())
    assert priced is not None and not priced.duplicated(order).any()
    assert priced[["forward","D"]].gt(0).all().all()
    assert (priced.vega.dropna()>=0).all() and (priced.gamma.dropna()>=0).all()
    assert priced[["delta","gamma","vega","theta"]].isna().eq(priced.iv.isna(),axis=0).all().all()
    row["greeks_rows"] = len(priced)
    row["no_forward"] = len(clean)-len(priced)
    row["iv_unavailable"] = int(priced.iv.isna().sum())
    row["finite_greeks"] = int(priced.iv.notna().sum())
    row["priced_snapshots"] = priced.quote_datetime.nunique()
    save(priced,greek_file)
    row.update(clean_sha256=digest(clean_file),greeks_sha256=digest(greek_file))
    save(events,tmp/"log"/(month+"_days.csv"))
    save(pd.DataFrame([row]),tmp/"log"/(month+".csv"))
    return month,len(clean),len(priced),row["iv_unavailable"]

def worker(month):
    # Keep exception messages and data values out of output, even on failure.
    try:
        return month_build(month)
    except Exception as ex:
        lines = [(Path(v.filename).name,v.lineno) for v in traceback.extract_tb(ex.__traceback__)]
        return (month,"FAILED",type(ex).__name__,lines)

if __name__=="__main__":
    months = [f"{y}-{i:02d}" for y in sys.argv[3:] for i in range(1,13)]
    assert months and set(sys.argv[3:]) <= {"2010","2011","2012"}
    for folder in ("clean","greeks","log"):
        (tmp/folder).mkdir(exist_ok=True,parents=True)
    rates()
    with ProcessPoolExecutor(max_workers=3) as pool:
        for result in pool.map(worker,months):
            print(*result,flush=True)
            if result[1]=="FAILED":
                pool.shutdown(wait=True,cancel_futures=True)
                raise SystemExit(1)
