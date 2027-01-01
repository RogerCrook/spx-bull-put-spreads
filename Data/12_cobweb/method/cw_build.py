"""Build 120 Cobweb months in a fresh local directory outside the thesis.
Run with the project environment, e.g. python -B cw_build.py PROJECT TEMP.
"""
import os
import sys
import io
import hashlib
import traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from datetime import date,timedelta
from functools import lru_cache
from collections import Counter
for k in ("MKL_NUM_THREADS","OPENBLAS_NUM_THREADS","NUMEXPR_NUM_THREADS"):
    os.environ[k]="1"
import pandas as pd
import numpy as np
from cw_reader import read_file,fingerprint

root=Path(sys.argv[1]).resolve()
tmp=Path(sys.argv[2]).resolve()
assert root!=tmp and root not in tmp.parents and "iclouddrive" not in str(tmp).lower()
data=root/"Data"
raw=data/"12_cobweb/raw/SPX"
method=Path(__file__).resolve().parent
if not (method/"sessions.csv").is_file():
    method=tmp/"method"
sys.path.insert(0,str(root/"Code"))
import s01_stage1_extract_simple as cleaning
import s07_stage2_greeks as pricing
cal=pd.read_csv(method/"sessions.csv",dtype={"Date":str,"end":str,"file_date":str})
assert len(cal)==2517 and cal.Date.is_unique and cal.file_date.is_unique
sessions=set(cal.Date)
months=sorted({d[:7] for d in sessions})
assert len(months)==120
fields=["quote_datetime","root","expiration","dte","strike","option_type","bid","ask","mid","spot","spot_quote"]
keys=["quote_datetime","root","expiration","option_type","strike"]
model=["forward","D","iv","delta","gamma","vega","theta"]

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def save(frame,path):
    # Only completed files receive their final name.
    part=path.with_suffix(".part")
    assert not path.exists() and not part.exists()
    frame.to_csv(part,index=False)
    with part.open("rb") as f:
        count=sum(block.count(b"\n") for block in iter(lambda:f.read(1048576),b""))
        f.seek(-1,2)
        assert f.read()==b"\n" and count==len(frame)+1
    part.rename(path)

def setup_rates():
    # The first day of the project rate files is 2011-12-01. Never overwrite
    # them. The extension uses the same annual percentages and maturities.
    old=pd.read_csv(method/"rates_before_project.csv")
    folder=tmp/"rates"
    folder.mkdir(exist_ok=True)
    assert old.observation_date.max()=="2011-11-30"
    for name in pricing.rates.FILES:
        ref=pd.read_csv(data/"03_treasury_bills"/(name+".csv"),na_values=".")
        extended=pd.concat([old[["observation_date",name]],ref],ignore_index=True)
        assert extended.observation_date.is_unique and extended.observation_date.is_monotonic_increasing
        extended.to_csv(folder/(name+".csv"),index=False)
    pricing.rates.FOLDER=str(data/"03_treasury_bills")
    orig=pricing.rates.load_rates()
    pricing.rates.FOLDER=str(folder)
    expanded=pricing.rates.load_rates()
    assert orig.equals(expanded.loc[orig.index]) and expanded.index.min()<=pd.Timestamp("2003-01-02")

# Last trading day of each quarter, including March 2013 within the 100-day
# window. The autumn 2010 weekly and quarterly can share a printed label.
quarter=set(cal.groupby(pd.to_datetime(cal.Date).dt.to_period("Q")).Date.max())
quarter.add("2013-03-28")
@lru_cache(None)
def normalize(tag,listed):
    x=date.fromisoformat(listed)
    if tag=="Quarterlys":
        q={"2007-10-01":"2007-09-28","2008-07-01":"2008-06-30"}.get(listed,listed)
        assert q in quarter
        return "SPXQ",q
    if tag=="regular":
        # Monthly contracts expired on the Saturday after the third Friday.
        # Their last trading day was two days earlier, three at Good Friday.
        if listed in {"2003-04-16","2008-03-19"}:
            return "SPX",(x+timedelta(days=3)).isoformat()
        if x.weekday()==3 and 14<=x.day<=20:
            return "SPX",(x+timedelta(days=2)).isoformat()
        if listed=="2010-06-29":
            return "SPXQ","2010-06-30"
        if listed in {"2010-08-04","2010-09-22"}:
            return None,None
        if listed=="2009-04-09":
            return "SPXW",listed
        # Untagged weekly and quarterly records have the same two-day
        # convention. Identify them from the calendar rather than prices.
        actual=x+timedelta(days=2)
        if actual.isoformat() in quarter:
            return "SPXQ",actual.isoformat()
        if actual.weekday()==4:
            return "SPXW",actual.isoformat()
        return None,None
    assert tag=="Weeklys"
    if listed in quarter and listed not in {"2010-03-31","2010-09-30"}:
        return "SPXQ",listed
    # Older weekly sections may show the Wednesday or Thursday before
    # the expiry. Resolve to that week's Friday or the last open day.
    if listed<="2010-12-09":
        assert 2<=x.weekday()<=4
        x+=timedelta(days=4-x.weekday())
        while x.isoformat() not in sessions:
            x-=timedelta(days=1)
    return "SPXW",x.isoformat()

def load_day(r):
    f=raw/(r.file_date+"-StockAndOptionQuoteForSPX.csv")
    spot,rows,h,issues=read_file(f)
    assert set(issues)<={"missing_key"} and np.isfinite(spot) and rows
    return spot,rows,h,issues

def make_day(r):
    spot,rows,h,issues=load_day(r)
    # A zero or negative index display is missing information. Never use
    # it as an underlying price. The official EOD spot remains available.
    if spot<=0:
        spot=np.nan
    # The grouping key uses the CBOE post-close convention. It does not
    # represent a verified observation timestamp for thinkBack.
    stamp=r.Date+" "+r.end+":00"
    info=dict(date=r.Date,file_date=r.file_date,sha256=h,chain=fingerprint(rows),
              raw_strike_rows=len(rows)+issues["missing_key"],no_key=issues["missing_key"],
              index_abs_error=round(abs(spot-r.Close),8),ambiguous_strikes=0,
              duplicate_sides=0,conflicting_sides=0)
    floor=(date.fromisoformat(r.Date)+timedelta(days=1)).isoformat()
    ceiling=(date.fromisoformat(r.Date)+timedelta(days=101)).isoformat()
    # Discard only impossible maturities before mapping. A final calendar
    # DTE check is performed by the original stage 1 function.
    sides=[]
    for tag,exp,k,cb,ca,pb,pa in rows:
        if not floor<=exp<=ceiling:
            continue
        series,expiry=normalize(tag,exp)
        if not series:
            info["ambiguous_strikes"]+=1
            continue
        for side,bid,ask in [("C",cb,ca),("P",pb,pa)]:
            sides.append((series,expiry,k,side,bid,ask))
    book=pd.DataFrame(sides,columns=["root","expiration","strike","option_type","bid","ask"])
    # At most one quote per side. Collapse literal repeats, then discard
    # all versions of any contract that still has conflicting prices.
    contract=["root","expiration","strike","option_type"]
    info["duplicate_sides"]=int(book.duplicated().sum())
    book=book.drop_duplicates()
    conflict=book.duplicated(contract,keep=False)
    info["conflicting_sides"]=int(conflict.sum())
    book=book.loc[~conflict].copy()
    book["quote_datetime"]=stamp
    # Trigger the project rule for an EOD mark. The displayed index stays
    # in spot_quote. The independent daily close becomes spot.
    book["underlying_bid"]=spot
    book["underlying_ask"]=spot
    stream=io.BytesIO()
    book.to_csv(stream,index=False)
    stream.seek(0)
    clean=cleaning.clean_one_file(stream,close=r.Close)
    assert clean is not None and not clean.empty
    assert clean.spot.eq(r.Close).all() and not clean.duplicated(keys).any()
    info["survivors"]=len(clean)
    return info,clean

def stage1(m):
    reports=[]
    processed=[]
    for r in cal[cal.Date.str.startswith(m)].itertuples():
        a,b=make_day(r)
        reports.append(a)
        processed.append(b)
    # Keep this unfiltered version in the scratch area only. It supports
    # an independent replay of the 2012 check including the known repeat.
    save(pd.DataFrame(reports),tmp/"log"/(m+".csv"))
    save(pd.concat(processed,ignore_index=True).sort_values(keys),tmp/"all"/("spx_"+m+".csv"))
    return m,len(reports)

def stage2(m):
    path="spx_"+m+".csv"
    records=pd.read_csv(tmp/"inventory.csv",keep_default_na=False)
    remove=set(records.loc[records.repeat_of!="","date"])
    clean=pd.read_csv(tmp/"all"/path)
    clean=clean[~clean.quote_datetime.str[:10].isin(remove)].copy()
    assert not clean.empty and not clean.duplicated(keys).any()
    save(clean,tmp/"clean"/path)
    pricing.rates.FOLDER=str(tmp/"rates")
    g=pricing.process_one_month(tmp/"clean"/path,pricing.rates.load_rates())
    assert not g.empty and list(g)==fields+model
    assert not g.duplicated(keys).any()
    assert g[["forward","D"]].gt(0).all().all()
    assert g[["delta","gamma","vega","theta"]].isna().eq(g.iv.isna(),axis=0).all().all()
    assert g.loc[g.iv.notna(),["vega","gamma","iv"]].ge(0).all().all()
    save(g,tmp/"greeks"/path)
    status=dict(month=m,clean_rows=len(clean),greeks_rows=len(g),no_forward=len(clean)-len(g),
                missing_iv=int(g.iv.isna().sum()),finite_greeks=int(g.iv.notna().sum()),
                clean_sha256=digest(tmp/"clean"/path),greeks_sha256=digest(tmp/"greeks"/path))
    save(pd.DataFrame([status]),tmp/"log"/(m+"_done.csv"))
    return m,len(g)

def safe(job):
    # Report only progress counts or a code location if validation stops.
    func,m=job
    try:
        return func(m)
    except Exception as e:
        return m,"FAILED",type(e).__name__,[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(e.__traceback__)]

def batch(func,run):
    failed=0
    with ProcessPoolExecutor(max_workers=3) as pool:
        for result in pool.map(safe,[(func,m) for m in run]):
            if result[1]=="FAILED":
                failed+=1
                if failed<=3:
                    print(result,flush=True)
            elif result[0].endswith("-12"):
                print(func.__name__,"through",result[0],flush=True)
    if failed:
        print("Months to check",failed,flush=True)
        raise SystemExit(1)

if __name__=="__main__":
    for folder in ("clean","greeks","log","all"):
        (tmp/folder).mkdir(exist_ok=True,parents=True)
    setup_rates()
    batch(stage1,[m for m in months if not (tmp/"all"/("spx_"+m+".csv")).exists()])
    inventory=pd.concat([pd.read_csv(tmp/"log"/(m+".csv")) for m in months],ignore_index=True)
    assert inventory.date.to_list()==cal.Date.to_list()
    # Use only earlier observations when checking for stale chains.
    first={}
    inventory["repeat_of"]=""
    for i,row in inventory.iterrows():
        if row.chain in first:
            inventory.at[i,"repeat_of"]=first[row.chain]
        else:
            first[row.chain]=row.date
    assert (inventory.repeat_of!="").sum()==19
    inventory.to_csv(tmp/"inventory.csv",index=False)
    print("Verified calendar and repeats",len(inventory),len(first),flush=True)
    batch(stage2,[m for m in months if not (tmp/"log"/(m+"_done.csv")).exists()])
    print("All months complete.",flush=True)
