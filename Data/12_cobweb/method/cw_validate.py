"""Check saved months and run end-of-day data comparisons only.
Arguments are PROJECT TEMP REPORTS and optionally the earlier 2012 report.
"""
from cw_build import *
from collections import defaultdict

output=Path(sys.argv[3])
prior=Path(sys.argv[4]) if len(sys.argv)>4 else None
output.mkdir(exist_ok=True,parents=True)
inventory=pd.read_csv(tmp/"inventory.csv",keep_default_na=False)
inventory["index_abs_error"]=pd.to_numeric(inventory.index_abs_error,errors="coerce")
dropped=set(inventory.loc[inventory.repeat_of!="","date"])
close=cal.set_index("Date").Close
clock=cal.set_index("Date").end
month_end=set(cal.groupby(cal.Date.str[:7]).Date.max())
previous=dict(zip(cal.Date.iloc[1:],cal.Date.iloc[:-1]))
following=dict(zip(cal.Date.iloc[:-1],cal.Date.iloc[1:]))
old_fields=["iv","delta","gamma","theta","vega"]
contract=["day","root","expiration","strike","option_type"]
monthly=[]
file_hash=[]
daily=[]
control=[]
overlap=defaultdict(list)
old_checks=[]
special=[]
index_checks=[]

def report(table,name):
    df=table if isinstance(table,pd.DataFrame) else pd.DataFrame(table)
    assert len(df)>0 and not {"bid","ask","mid","strike","option_type"}.intersection(df.columns)
    save(df,output/(name+".csv"))

def verify(m):
    name="spx_"+m+".csv"
    a=inventory[inventory.date.str.startswith(m)]
    ok=a[a.repeat_of==""]
    done=pd.read_csv(tmp/"log"/(m+"_done.csv")).iloc[0]
    p=tmp/"clean"/name
    q=tmp/"greeks"/name
    assert digest(p)==done.clean_sha256 and digest(q)==done.greeks_sha256
    c=pd.read_csv(p)
    g=pd.read_csv(q)
    assert list(c)==fields and list(g)==fields+model
    assert len(c)==done.clean_rows==ok.survivors.sum() and len(g)==done.greeks_rows
    assert not c.duplicated(keys).any() and not g.duplicated(keys).any()
    assert not c.drop(columns=["spot_quote"]).isna().any().any()
    days=c.quote_datetime.str[:10]
    assert set(days)==set(ok.date) and set(days).isdisjoint(dropped)
    assert c.quote_datetime.eq(days+" "+days.map(clock)+":00").all()
    assert np.allclose(c.spot,days.map(close),atol=1e-8,rtol=0)
    assert c.spot_quote.isna().eq(days.map(ok.set_index("date").index_abs_error).isna()).all()
    assert c.spot_quote.dropna().gt(0).all()
    exp=pd.to_datetime(c.expiration)
    assert c.dte.eq((exp-pd.to_datetime(days)).dt.days).all()
    assert c.root.isin(["SPX","SPXW","SPXQ"]).all()
    assert (exp[c.root=="SPX"].dt.weekday==5).all()
    assert exp[c.root=="SPX"].dt.day.between(16,22).all()
    assert c.loc[c.root=="SPXQ","expiration"].isin(quarter).all()
    assert exp[c.root=="SPXW"].dt.weekday.isin([3,4]).all()
    assert c.option_type.isin(["P","C"]).all() and c.dte.between(4,100).all()
    assert (c.bid>=.025).all() and (c.ask>c.bid).all()
    assert np.allclose(c.mid,(c.ask+c.bid)/2,atol=1e-10,rtol=0)
    ratio=c.strike/c.spot
    assert np.where(c.option_type=="P",ratio.between(.3,1.08),ratio.between(.97,1.03)).all()
    # One call and one put with the same strike generate one pair.
    group=["quote_datetime","root","expiration"]
    paired=c.duplicated(group+["strike"])
    valid=paired.groupby([c[k] for k in group]).transform("sum")>=3
    pd.testing.assert_frame_equal(c[valid].reset_index(drop=True),g[fields],check_dtype=False,
                                  check_exact=False,rtol=0,atol=1e-9)
    assert g[["D","forward"]].gt(0).all().all() and np.isfinite(g[["D","forward"]]).all().all()
    assert np.isfinite(g.loc[g.iv.notna(),model]).all().all()
    assert g.loc[g.iv.isna(),old_fields].isna().all().all()
    assert g.loc[g.iv.notna(),["iv","gamma","vega"]].ge(0).all().all()
    assert done.finite_greeks==g.iv.notna().sum()
    # Check the earlier date assignment using changes in the nearest
    # available forward rather than relying on the exported index alone.
    fst=g.sort_values(["quote_datetime","dte","root"]).drop_duplicates("quote_datetime")
    first_fwd=dict(zip(fst.quote_datetime.str[:10],fst.forward))
    count=Counter(g.quote_datetime.str[:10])
    finite=Counter(g.loc[g.delta.notna(),"quote_datetime"].str[:10])
    band=Counter(g.loc[g.delta.notna() & g.option_type.eq("P") & g.dte.between(45,90),"quote_datetime"].str[:10])
    for row in a.itertuples():
        d=row.date
        assert digest(raw/(row.file_date+"-StockAndOptionQuoteForSPX.csv"))==row.sha256
        daily.append(dict(day=d,file_date=row.file_date,repeat_of=row.repeat_of,
            missing_vendor_index=int(pd.isna(row.index_abs_error)),
            index_gap_over_0_10=int(row.index_abs_error>.10),unassigned_strikes=row.ambiguous_strikes,
            conflict_rows=row.conflicting_sides,clean_rows=0 if row.repeat_of else row.survivors,
            rows_with_forward=count[d],finite_delta=finite[d],finite_puts_45_90=band[d]))
        index_checks.append([d,first_fwd.get(d,np.nan)])
    monthly.append(dict(month=m,sessions=len(a),full_chain_repeats=len(a)-len(ok),
        clean_sessions=len(ok),sessions_with_forward=len(count),sessions_with_finite_delta=len(finite),
        sessions_with_finite_45_90_put=len(band),raw_strike_rows=a.raw_strike_rows.sum(),
        no_expiry_or_strike=a.no_key.sum(),ambiguous_strike_rows=a.ambiguous_strikes.sum(),
        conflicting_side_rows=a.conflicting_sides.sum(),missing_vendor_index=ok.index_abs_error.isna().sum(),
        clean_rows=len(c),puts=c.option_type.eq("P").sum(),calls=c.option_type.eq("C").sum(),
        spx=c.root.eq("SPX").sum(),spxw=c.root.eq("SPXW").sum(),spxq=c.root.eq("SPXQ").sum(),
        no_forward=len(c)-len(g),greeks_rows=len(g),no_iv=g.iv.isna().sum(),
        finite_greeks=g.iv.notna().sum(),finite_puts_45_90=sum(band.values())))
    file_hash.append(dict(month=m,clean_sha256=done.clean_sha256,greeks_sha256=done.greeks_sha256))
    return c,g

def combine(clean,greeks):
    # Preserve cleaned quotes for the price statistics even if there was no
    # parity forward or the IV solver returned an empty value.
    pair=clean.merge(greeks[keys+model],on=keys,how="left",validate="one_to_one")
    pair["day"]=pair.quote_datetime.str[:10]
    return pair[contract+["dte","bid","ask","mid","spot"]+model]

def get_time(x,kind):
    t=x.quote_datetime
    end=t.str[:10].map(clock)
    assert end.notna().all()
    if kind=="stock":
        end=end.str[:2]+":00"
    return x[t.str[11:16]==end].copy()

def reference_month(m,c,g):
    name="spx_"+m+".csv"
    if m[:4] not in {"2010","2011","2012"}:
        return
    here=combine(c,g)
    # These are the already validated OptionsDX cleaned and priced files.
    dx=data/"11_optionsdx"
    dc=get_time(pd.read_csv(dx/"clean"/name),"stock")
    dg=get_time(pd.read_csv(dx/"greeks"/name),"stock")
    overlap[("OptionsDX",m[:4])].append((here,combine(dc,dg)))
    if m[:4]!="2012":
        return
    orig=pd.read_csv(data/"02_clean"/name)
    ref=pd.read_csv(data/"04_greeks"/name)
    oc=get_time(orig,"options")
    og=get_time(ref,"options")
    assert set(oc.quote_datetime.str[:10])==set(cal.loc[cal.Date.str.startswith(m),"Date"])
    for label,ref_book,ref_g in [("CBOE_EOD",oc,og),("CBOE_stock",get_time(orig,"stock"),get_time(ref,"stock"))]:
        overlap[(label,"2012")].append((here,combine(ref_book,ref_g)))
    # This independently reproduces the saved CBOE EOD model results.
    pricing.rates.FOLDER=str(data/"03_treasury_bills")
    stream=io.BytesIO()
    oc.to_csv(stream,index=False)
    stream.seek(0)
    repriced=pricing.process_one_month(stream,pricing.rates.load_rates())
    repriced.quote_datetime=repriced.quote_datetime.astype(str)
    repriced.expiration=repriced.expiration.astype(str)
    aligned=og.merge(repriced,on=keys,suffixes=["","_test"],validate="one_to_one")
    assert len(aligned)==len(og)==len(repriced)
    for f in model:
        assert np.allclose(aligned[f],aligned[f+"_test"],atol=1.01e-6,rtol=0,equal_nan=True)
    control.append(dict(month=m,clean_cboe_rows=len(oc),repriced_rows=len(repriced),
                        sessions=oc.quote_datetime.nunique(),agree_at_saved_precision=True))
    ident=pd.concat([oc,c])[["expiration","root"]].drop_duplicates()
    assert ident.expiration.is_unique
    if m=="2012-10":
        # Restore the stale date only for a separate comparison against
        # the historical all-observations report. Keep it out of all files.
        old=pd.read_csv(tmp/"all"/name)
        one=old[old.quote_datetime.str.startswith("2012-10-19")].copy()
        assert len(one)>0
        pricing.rates.FOLDER=str(tmp/"rates")
        stream=io.BytesIO()
        one.to_csv(stream,index=False)
        stream.seek(0)
        x=pricing.process_one_month(stream,pricing.rates.load_rates())
        x.quote_datetime=x.quote_datetime.astype(str)
        x.expiration=x.expiration.astype(str)
        special.append(combine(one,x))

def finalize():
    mon=pd.DataFrame(monthly)
    year=mon.drop(columns="month").groupby(mon.month.str[:4].rename("year")).sum().reset_index()
    day=pd.DataFrame(daily)
    assert len(mon)==120 and len(day)==2517 and day.day.is_unique
    assert year.clean_sessions.sum()==2498 and year.full_chain_repeats.sum()==19
    assert (year.clean_rows==year.no_forward+year.greeks_rows).all()
    assert (year.greeks_rows==year.finite_greeks+year.no_iv).all()
    report(year,"annual")
    report(mon,"monthly")
    report(day,"session_coverage")
    exceptions=day[(day.repeat_of!="")|(day.missing_vendor_index==1)|(day.index_gap_over_0_10==1)|
                   (day.conflict_rows>0)|(day.unassigned_strikes>0)|(day.finite_puts_45_90==0)]
    report(exceptions,"exceptions")
    report(file_hash,"file_checks")
    report(control,"cboe_control")
    report(inventory[["date","file_date","sha256"]],"source_checks")
    # Missing days break the difference series. Never compare changes
    # spanning a gap with reference changes spanning just one day.
    ss=pd.DataFrame(index_checks,columns=["date","forward"]).set_index("date")
    ss["index"]=close
    rows=[]
    for year,part in ss.groupby(ss.index.str[:4]):
        a=part["forward"].diff()
        b=part["index"].diff()
        common=pd.concat([a,b,b.shift(-1),b.shift(1)],axis=1)
        common.columns=["change","assigned","filename","earlier"]
        common=common.dropna()
        year_data=inventory[inventory.date.str.startswith(year)]
        rows.append(dict(year=year,session_changes=len(common),
            corr_assigned=common.change.corr(common.assigned),
            corr_filename=common.change.corr(common.filename),
            corr_one_earlier=common.change.corr(common.earlier),
            index_matches_within_0_01=int((year_data.index_abs_error<=.01001).sum()),
            reported_index_dates=int(year_data.index_abs_error.notna().sum())))
    report(rows,"date_checks")
    print("Calendar, filters and saved data checked",len(day),sum(mon.clean_rows),sum(mon.finite_greeks),flush=True)

def previous_check(w,r):
    # Compare both the final population and the original version that
    # included 19 October. Use the precision of the earlier report.
    if prior is None:
        return
    hist=pd.read_csv(prior/"greeks.csv")
    assert len(special)==1
    for subset,obs in [("Omit duplicate",w),("All matched",pd.concat([w,*special],ignore_index=True))]:
        rows=hist[(hist.method=="Recalculated")&(hist.subset==subset)&hist.scope.eq("Puts 45-90")]
        assert len(rows)==5
        a=r[(r.option_type=="P")&r.dte.between(45,90)]
        p=a.merge(obs,on=contract,suffixes=("_ref","_cw"),validate="one_to_one")
        for old in rows.itertuples():
            f=old.field
            usable=p.dropna(subset=[f+"_cw",f+"_ref"])
            gap=usable[f+"_cw"]-usable[f+"_ref"]
            diff=gap.abs()
            test=dict(paired=len(gap),sessions=usable.day.nunique(),signed_mean=gap.mean(),
                abs_mean=diff.mean(),abs_p50=diff.median(),abs_p95=diff.quantile(.95),
                abs_p99=diff.quantile(.99),correlation=usable[f+"_cw"].corr(usable[f+"_ref"]))
            if f=="delta":
                test["delta_abs_over_001_share"]=(diff>.01000001).mean()
            for k,v in test.items():
                exp=getattr(old,k)
                old_checks.append(dict(sample=subset,field=f,measure=k,prior=exp,current=v,
                                       agrees=bool(abs(exp-v)<=5.01e-10)))
    report(old_checks,"repeat_checks_2012")
    fail=sum(not c["agrees"] for c in old_checks)
    print("Checks against earlier comparison",len(old_checks),"differences",fail,flush=True)
    assert fail==0

def stats(p):
    # Only compare a metric if both feeds supplied it. Test absolute
    # thresholds after removing binary floating-point representation noise.
    gap=(p.mid_cw-p.mid_ref).round(9).abs()
    exact=(p.bid_cw==p.bid_ref)&(p.ask_cw==p.ask_ref)
    delta=(p.delta_cw-p.delta_ref).round(9).abs().dropna()
    return dict(matched=len(p),shared_days=p.day.nunique(),both_exact=exact.mean(),
        mid_within_0_10=(gap<=.10).mean(),mid_gap_median=gap.median(),mid_gap_p95=gap.quantile(.95),
        delta_pairs=len(delta),delta_p95=delta.quantile(.95),delta_over_0_01=(delta>.01).sum(),
        delta_share_over_0_01=(delta>.01).mean())

def compare():
    totals=[]
    monthly_stats=[]
    by_end=[]
    metrics=[]
    flagged=[]
    timing=[]
    for (vendor,yr),items in overlap.items():
        w=pd.concat([item[0] for item in items],ignore_index=True)
        r=pd.concat([item[1] for item in items],ignore_index=True)
        common_days=set(w.day)&set(r.day)
        if vendor=="CBOE_EOD":
            previous_check(w,r)
        p=w.merge(r,on=contract,suffixes=("_cw","_ref"),validate="one_to_one")
        assert (p.dte_cw==p.dte_ref).all()
        p["dte"]=p.dte_ref
        label=dict(reference=vendor,year=yr)
        for side,lo,hi in [("P",45,90),("P",4,100),("C",4,100)]:
            def select(x):
                return x[(x.option_type==side)&x.dte.between(lo,hi)]
            shared=select(p)
            ref=select(r)
            cob=select(w)
            group=dict(**label,side=side,min_dte=lo,max_dte=hi)
            common=ref.day.isin(common_days)
            totals.append(dict(**group,cobweb_days=w.day.nunique(),reference_days=r.day.nunique(),
                cobweb_rows=len(cob),reference_rows=len(ref),reference_rows_common=common.sum(),
                coverage=len(shared)/len(ref),coverage_common=len(shared)/common.sum(),**stats(shared)))
            for f in ["bid","ask","mid","spread","forward","D",*old_fields]:
                def source(s):
                    if f=="spread":
                        return shared["ask"+s]-shared["bid"+s]
                    return shared[f+s]
                a=source("_cw")
                b=source("_ref")
                delta=(a-b).round(9).dropna()
                absdiff=delta.abs()
                metrics.append(dict(**group,field=f,matched=len(shared),finite=len(delta),
                    missing_cobweb=a.isna().sum(),missing_reference=b.isna().sum(),
                    signed_mean=delta.mean(),abs_mean=absdiff.mean(),abs_median=absdiff.median(),
                    abs_p95=absdiff.quantile(.95),abs_p99=absdiff.quantile(.99)))
            if lo!=45:
                continue
            for d,x in shared.groupby(shared.day.str[:7]):
                monthly_stats.append(dict(**label,month=d,**stats(x)))
            for end,x in shared.groupby(shared.day.isin(month_end)):
                by_end.append(dict(**label,month_end=end,**stats(x)))
            for d,x in shared.groupby("day"):
                mid=(x.mid_cw-x.mid_ref).abs().round(9)
                if mid.median()>.10:
                    flagged.append(dict(**label,day=d,month_end=d in month_end,matched=len(x),
                                        median_abs_mid_gap=mid.median(),share_within_0_10=(mid<=.10).mean()))
            # Timing check over an identical reference sample. Require
            # the same contract to be available on all three dates.
            q=ref[contract+["mid"]].copy()
            for shift,mapping in [("assigned",None),("filename",following),("earlier",previous)]:
                cand=w[contract+["mid"]].copy()
                if mapping is not None:
                    cand["day"]=cand.day.map(mapping)
                cand=cand[cand.day.notna()].rename(columns={"mid":"mid_"+shift})
                q=q.merge(cand,on=contract,validate="one_to_one")
            for shift in ["assigned","filename","earlier"]:
                dev=(q["mid_"+shift]-q.mid).abs().round(9)
                timing.append(dict(**label,compare_on=shift,common_pairs=len(q),
                                   days=q.day.nunique(),median_abs_gap=dev.median(),mid_within_0_10=(dev<=.10).mean()))
    report(totals,"comparison")
    report(metrics,"errors")
    report(monthly_stats,"comparison_monthly")
    report(by_end,"month_ends")
    report(flagged,"flagged_dates")
    report(timing,"timing")
    print("Reference/year sets",len(overlap),"covered",len(totals),"slices",flush=True)

if __name__=="__main__":
    try:
        for m in months:
            c,g=verify(m)
            reference_month(m,c,g)
            if m.endswith("12"):
                print("Verified through",m,flush=True)
        finalize()
        compare()
    except Exception as e:
        print("Check stopped",m,type(e).__name__,[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(e.__traceback__)],flush=True)
        raise SystemExit(1)
