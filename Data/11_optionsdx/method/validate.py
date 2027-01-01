"""Verify staged files and compare the complete 2012 overlap against Cboe.

Run after build.py. Arguments are the project path, the same temporary
directory, and a new directory for summaries. An optional fourth argument
points to the original 2012 comparison folder.
"""
import io
import os
from pathlib import Path
import sys
import numpy as np
import pandas as pd
from build import digest, save, data, tmp, ref, pricing, cleaning
out = Path(sys.argv[3])
out.mkdir(parents=True,exist_ok=True)
previous = Path(sys.argv[4]) if len(sys.argv)>4 else None
months = [f"{y}-{m:02d}" for y in [2012,2011,2010] for m in range(1,13)]
key = ["quote_datetime","root","expiration","option_type","strike"]
values = ["forward","D","iv","delta","gamma","vega","theta"]
base = ["quote_datetime","root","expiration","dte","strike","option_type","bid","ask","mid","spot","spot_quote"]
sessions = pd.read_csv(ref/"sessions.csv",dtype=str).set_index("date").close
schedule = []
summary = []
controls = []
pricing.rates.FOLDER = str(data/"03_treasury_bills")
bills = pricing.rates.load_rates()

def output(frame,name):
    # Write summaries only. Replace a previous result only in a fresh output folder.
    path = out/(name+".csv")
    assert not path.exists()
    save(frame,path)

def same(a,b,cols):
    # The order should also agree. Compare numeric results with a tolerance
    # for the final six-place rounding, treating two missing values as equal.
    assert len(a)==len(b)
    for c in cols:
        if pd.api.types.is_numeric_dtype(a[c]):
            assert np.allclose(a[c],b[c],atol=1.01e-6,rtol=0,equal_nan=True),c
        else:
            assert a[c].reset_index(drop=True).equals(b[c].reset_index(drop=True)),c

def verify_month(m):
    fname = "spx_"+m+".csv"
    paths = [tmp/sub/fname for sub in ["clean","greeks"]]
    counts = pd.read_csv(tmp/"log"/(m+".csv")).iloc[0]
    days = pd.read_csv(tmp/"log"/(m+"_days.csv"),keep_default_na=False)
    if "empty_times" not in days:
        # Earlier uninterrupted months passed a strict check on every timestamp.
        days["empty_times"] = ""
    days["blank_books"] = days.empty_times.str.split().str.len()
    assert (days.expected==days.missing+days.blank_books+days.kept).all()
    assert (days.received==days.removed+days.blank_books+days.kept).all()
    schedule.append(days)
    summary.append(counts)
    assert counts.month==m and days.date.is_unique
    assert counts.clean_sha256==digest(paths[0]) and counts.greeks_sha256==digest(paths[1])
    c,g = [pd.read_csv(p) for p in paths]
    assert list(c.columns)==base and list(g.columns)==base+values
    assert (len(c),len(g))==(counts.clean_rows,counts.greeks_rows)
    assert not c.duplicated(key).any() and not g.duplicated(key).any()
    assert not c.isna().any().any() and c.root.isin(["SPX","SPXW","SPXQ"]).all()
    assert c.option_type.isin(["C","P"]).all()
    assert c.quote_datetime.str.startswith(m).all()
    t = pd.to_datetime(c.quote_datetime)
    actual = (pd.to_datetime(c.expiration)-t.dt.normalize()).dt.days
    assert (actual==c.dte).all() and c.dte.between(4,100).all()
    assert (c.spot>0).all() and (c.spot==c.spot_quote).all()
    assert (c.bid>=.025).all() and (c.ask>c.bid).all()
    assert np.allclose(c.mid,(c.bid+c.ask)/2,atol=1e-10,rtol=0)
    k = c.strike/c.spot
    assert np.where(c.option_type=="P",k.between(.30,1.08),k.between(.97,1.03)).all()
    # Check the actual retained clock against the full calendar, including
    # missing and short sessions. Day/time counts alone cannot catch a shift.
    observed = set(c.quote_datetime.unique())
    wanted = set()
    for r in days.itertuples():
        if not r.close:
            assert r.date not in sessions.index
            continue
        assert r.close==sessions[r.date]
        grid = pd.date_range(r.date+" 09:30",r.date+" "+r.close,freq="30min")
        for q in grid:
            if q.strftime("%H:%M") not in r.missing_times.split()+r.empty_times.split():
                if q.hour==9:
                    q += pd.Timedelta(seconds=10)
                wanted.add(str(q))
    assert wanted==observed and len(wanted)==counts.clean_snapshots
    # A forward is possible only when at least three strikes have both sides.
    paired = c.duplicated(["quote_datetime","root","expiration","strike"])
    ok = paired.groupby([c.quote_datetime,c.root,c.expiration]).transform("sum")>=3
    same(c.loc[ok],g,base)
    assert g[["forward","D"]].gt(0).all().all() and len(c)-len(g)==counts.no_forward
    assert np.isfinite(g[["forward","D"]]).all().all()
    finite = g.iv.notna()
    assert np.isfinite(g.loc[finite,values]).all().all()
    assert g.loc[~finite,values[2:]].isna().all().all()
    assert finite.sum()==counts.finite_greeks and (~finite).sum()==counts.iv_unavailable
    assert (g.loc[finite,["gamma","vega","iv"]]>=0).all().all()
    return c,g

def control(m,c,g):
    # Rebuild the first Cboe session of the month from the original raw
    # day, including the post-close official index substitution. Reprice
    # only the shared-clock portion for a separate check of the code path.
    day = c.quote_datetime.min()[:10]
    raw, = (data/"01_raw_options").glob("*"+day+".csv")
    idx = pd.read_csv(data/"07_index_close/GSPC_daily.csv",usecols=["Date","Close"])
    official = float(idx.set_index("Date").at[day,"Close"])
    source = cleaning.clean_one_file(raw,official)
    original = c[c.quote_datetime.str.startswith(day)].copy()
    original.quote_datetime = pd.to_datetime(original.quote_datetime)
    original.expiration = pd.to_datetime(original.expiration)
    same(source.sort_values(key),original.sort_values(key),base)
    tm = source.quote_datetime.dt
    z = source[(tm.minute%30==0)&(tm.hour<16)].copy()
    stream = io.BytesIO()
    z.to_csv(stream,index=False)
    stream.seek(0)
    calc = pricing.process_one_month(stream,bills)
    expected = g[g.quote_datetime.isin(calc.quote_datetime.astype(str))].copy()
    expected.quote_datetime = pd.to_datetime(expected.quote_datetime)
    expected.expiration = pd.to_datetime(expected.expiration)
    assert len(expected)>0
    same(calc.sort_values(key),expected.sort_values(key),base+values)
    controls.append(dict(month=m,session=day,stage1_rows=len(source),stage2_rows=len(calc),
                         stage1_pass=True,stage2_pass=True))

def segment(frame):
    clock = frame.quote_datetime.str[11:16]
    end = frame.quote_datetime.str[:10].map(sessions)
    assert end.notna().all()
    shared = (clock>"09:30") & (clock<=end) & clock.str[3:].isin(["00","30"])
    z = frame.loc[shared].copy()
    z["segment"] = np.where(clock[shared]==end[shared],"stock_close","intraday")
    return z

def describe(diff):
    # Round the differences before testing decimal thresholds so binary
    # floating point noise cannot turn 0.010000 into a failure.
    d = diff.round(9)
    d = d[np.isfinite(d)]
    a = d.abs()
    return dict(finite=len(a),mean_signed=d.mean(),mean_abs=a.mean(),median_abs=a.median(),
                p95_abs=a.quantile(.95),p99_abs=a.quantile(.99),over_0_01=int((a>.01).sum()),
                share_over_0_01=(a>.01).mean(),over_0_10=int((a>.10).sum()),
                share_within_0_10=(a<=.10).mean())

def book_stats(pair):
    bid = (pair.bid_dx-pair.bid_cb).abs().round(9)
    ask = (pair.ask_dx-pair.ask_cb).abs().round(9)
    gap = (pair.mid_dx-pair.mid_cb).abs().round(9)
    return dict(matched=len(pair),both_identical=int(((bid==0)&(ask==0)).sum()),
                both_within_0_01=int(((bid<=.01)&(ask<=.01)).sum()),
                mid_within_0_10=int((gap<=.10).sum()),mid_share_within_0_10=(gap<=.10).mean(),
                mid_gap_median=gap.median(),mid_gap_p95=gap.quantile(.95),mid_gap_p99=gap.quantile(.99))

def compare(m,c,g):
    name = "spx_"+m+".csv"
    cb = pd.read_csv(data/"02_clean"/name)
    cb_g = pd.read_csv(data/"04_greeks"/name)
    assert list(cb)==base and list(cb_g)==base+values
    control(m,cb,cb_g)
    # Compare the series assigned to each expiry irrespective of price.
    ident = pd.concat([cb[["expiration","root"]],c[["expiration","root"]]]).drop_duplicates()
    assert ident.expiration.is_unique
    z = segment(cb)
    w = segment(c)
    cb_p = segment(cb_g)
    dx_p = segment(g)
    # Inner joins for prices. Compute coverage denominators BEFORE the join.
    join = key+["dte","segment"]
    pairs = z.merge(w,on=join,validate="one_to_one",suffixes=("_cb","_dx"))
    pg = cb_p.merge(dx_p,on=join,validate="one_to_one",suffixes=("_cb","_dx"))
    for area in ["intraday","stock_close"]:
        for side,low,high in [("P",45,90),("P",4,100),("C",4,100)]:
            def part(x):
                return x[(x.segment==area)&(x.option_type==side)&x.dte.between(low,high)]
            a,b,p,h = [part(q) for q in (z,w,pairs,pg)]
            eligible = int(a.quote_datetime.isin(w.quote_datetime).sum())
            result = dict(month=m,segment=area,side=side,min_dte=low,max_dte=high,
                cboe_rows=len(a),dx_rows=len(b),cboe_at_shared_times=eligible,
                coverage=len(p)/len(a),coverage_shared=len(p)/eligible,**book_stats(p))
            delta = (h.delta_dx-h.delta_cb).abs().round(9)
            result.update(priced_pairs=len(h),finite_delta=int(delta.notna().sum()),
                delta_over_0_01=int((delta>.01).sum()),delta_p95=delta.quantile(.95))
            by_month.append(result)
    # Retain only matched inputs in memory until year-wide quantiles
    # have been computed. No matched quotes are ever written to disk.
    for frame,fields,container in [(pairs,["bid","ask","mid","spot"],books),(pg,values,models)]:
        subset = frame[["quote_datetime","segment","option_type","dte","strike"]+
                       [f+"_"+s for f in fields for s in ("cb","dx")]].copy()
        container.append(subset)

def evaluate():
    bp, gp = pd.concat(books,ignore_index=True),pd.concat(models,ignore_index=True)
    books.clear()
    models.clear()
    records = []
    prices = []
    checks = []
    monthly = pd.DataFrame(by_month)
    if previous:
        prior = pd.read_csv(previous/"greeks.csv")
        prior = prior[(prior.scope=="30-108% of spot")&(prior.method=="Recalculated")].set_index("field")
        old_months = pd.read_csv(previous/"greek_checks.csv")
        # The last line of the old table is the annual total. Its paired
        # column excludes missing deltas in both the monthly and annual counts.
        old_months = old_months[old_months.month!="All"]
        assert len(old_months)==12
    for area in ["intraday","stock_close"]:
        for side,lo,hi in [("P",45,90),("P",4,100),("C",4,100)]:
            scope = dict(segment=area,side=side,min_dte=lo,max_dte=hi)
            v = monthly[(monthly.segment==area)&(monthly.side==side)&(monthly.min_dte==lo)]
            def cut(frame):
                return frame[(frame.segment==area)&(frame.option_type==side)&frame.dte.between(lo,hi)]
            p = cut(bp)
            h = cut(gp)
            assert len(v)==12 and len(p)==v.matched.sum() and len(h)==v.priced_pairs.sum()
            n = int(v.cboe_rows.sum())
            avail = int(v.cboe_at_shared_times.sum())
            prices.append(dict(**scope,cboe_rows=n,dx_rows=int(v.dx_rows.sum()),
                cboe_at_shared_times=avail,coverage=len(p)/n,coverage_shared=len(p)/avail,
                **book_stats(p)))
            for field in ["bid","ask","mid","spread","spot"]+values:
                q = h if field in values else p
                if field=="spot":
                    q = p.drop_duplicates("quote_datetime")
                def field_value(s):
                    if field=="spread":
                        return q["ask_"+s]-q["bid_"+s]
                    return q[field+"_"+s]
                dx = field_value("dx")
                cb = field_value("cb")
                diff = describe(dx-cb)
                records.append(dict(**scope,field=field,matched=len(q),dx_missing=dx.isna().sum(),
                    cboe_missing=cb.isna().sum(),**diff))
                if previous and area=="intraday" and lo==45 and field in values[2:]:
                    before = prior.loc[field]
                    now = dict(matched_contracts=len(h),missing_cboe=cb.isna().sum(),
                        missing_method=dx.isna().sum(),common_finite=diff["finite"],
                        zeros_method=int((dx==0).sum()),bias_dx_minus_cboe=diff["mean_signed"],
                        abs_mean=diff["mean_abs"],abs_p50=diff["median_abs"],
                        abs_p95=diff["p95_abs"],abs_p99=diff["p99_abs"],corr=dx.corr(cb))
                    if field=="delta":
                        now["share_delta_abs_over_001"]=diff["share_over_0_01"]
                    for k,value in now.items():
                        checks.append(dict(field=field,statistic=k,previous=before[k],current=value,
                            agrees=bool(abs(value-before[k])<=5.01e-10)))
            if lo==45 and area=="intraday":
                # Use all matched observations, including every outlier.
                gap = (p.mid_dx-p.mid_cb).round(9).abs()
                median = gap.groupby(p.quote_datetime).median()
                flags = median[median>.10].rename("median_abs_mid_gap").reset_index()
                flags["matched_puts"] = flags.quote_datetime.map(p.groupby("quote_datetime").size())
                output(flags,"flagged_snapshots_2012")
                if previous:
                    for k,col in [("paired","finite_delta"),("recalculated_delta_gap_over_001","delta_over_0_01")]:
                        for new,old in zip(v.itertuples(),old_months.itertuples(),strict=True):
                            assert new.month.replace("-","")==str(old.month)
                            checks.append(dict(field="delta",statistic=new.month+" "+k,
                                previous=getattr(old,k),current=getattr(new,col),
                                agrees=getattr(old,k)==getattr(new,col)))
    output(monthly,"comparison_monthly_2012")
    output(pd.DataFrame(records),"errors_2012")
    output(pd.DataFrame(prices),"coverage_2012")
    output(pd.DataFrame(controls),"cboe_controls_2012")
    if checks:
        checks = pd.DataFrame(checks)
        output(checks,"repeat_checks_2012")
        print("Repeat checks",len(checks),"differing",int((~checks.agrees).sum()),flush=True)
        assert checks.agrees.all()
    print("2012 coverage",prices[0],flush=True)
    print("2012 delta",[r for r in records if r["segment"]=="intraday" and r["min_dte"]==45 and r["field"]=="delta"],flush=True)

def finish():
    inventory = pd.DataFrame(summary).sort_values("month").reset_index(drop=True)
    days = pd.concat(schedule,ignore_index=True).sort_values("date")
    assert len(inventory)==36 and inventory.month.is_unique and days.date.is_unique
    assert set(days.loc[days.expected>0,"date"])==set(sessions.index)
    assert {f.stem for f in (tmp/"clean").glob("*.csv")}=={"spx_"+m for m in months}
    assert {f.stem for f in (tmp/"greeks").glob("*.csv")}=={"spx_"+m for m in months}
    assert not list(tmp.rglob("*.part"))
    cols = ["month","raw_sha256","clean_sha256","greeks_sha256"]
    output(inventory[cols],"file_checks")
    inv = inventory.drop(columns=cols[1:])
    inv["sessions"] = 0
    for i,month in enumerate(inv.month):
        d = days[days.date.str.startswith(month)]
        totals = dict(sessions=(d.expected>0).sum(),sessions_present=(d.kept>0).sum(),
            sessions_complete=((d.expected>0)&(d.kept==d.expected)).sum(),
            full_intraday=((d.expected>0)&(d.expected_interior==d.kept_interior)).sum(),
            expected_snapshots=d.expected.sum(),vendor_snapshots=d.received.sum(),
            snapshots_missing=d.missing.sum(),blank_snapshots=d.blank_books.sum(),snapshots_removed=d.removed.sum(),
            intraday_expected=d.expected_interior.sum(),intraday_present=d.kept_interior.sum(),
            stock_closes=d.got_close.sum())
        for k,val in totals.items():
            inv.loc[i,k] = int(val)
        assert d.kept.sum()==inv.loc[i,"clean_snapshots"]
    inv = inv.astype({col:"int64" for col in inv.columns if col!="month"})
    annual = inv.drop(columns="month").groupby(inv.month.str[:4].rename("year")).sum().reset_index()
    output(inv,"monthly")
    output(annual,"annual")
    output(days[(days.missing>0)|(days.removed>0)|(days.blank_books>0)],"calendar_exceptions")
    print(annual[["year","clean_rows","greeks_rows","finite_greeks","clean_snapshots",
        "snapshots_missing","snapshots_removed","full_intraday","sessions"]].to_string(index=False))

if __name__=="__main__":
    import traceback
    import time
    books,models,by_month = [],[],[]
    try:
        for m in months:
            # With an active build the per-month log is the completion marker.
            # Never attempt to read an unfinished file.
            for i in range(241):
                if (tmp/"log"/(m+".csv")).exists():
                    break
                time.sleep(2)
            c,g = verify_month(m)
            if m.startswith("2012"):
                compare(m,c,g)
            print("Validated",m,len(c),len(g),flush=True)
            del c,g
            if m=="2012-12":
                evaluate()
        finish()
    except Exception as exc:
        print("Validation stopped",m,type(exc).__name__,
              [(Path(frame.filename).name,frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)],flush=True)
        raise SystemExit(1)
