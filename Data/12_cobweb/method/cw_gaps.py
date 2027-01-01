"""Explain coverage gaps without filling them. Run after cw_validate.py with the same paths."""
from cw_build import *
target=Path(sys.argv[3])
day=pd.read_csv(target/"session_coverage.csv",keep_default_na=False)
gap=day[day.finite_puts_45_90==0]
results=[]
for month,part in gap.groupby(gap.day.str[:7]):
    name="spx_"+month+".csv"
    clean=pd.read_csv(tmp/"clean"/name)
    greeks=pd.read_csv(tmp/"greeks"/name)
    for row in part.itertuples():
        d=row.day
        c=clean[clean.quote_datetime.str[:10]==d]
        g=greeks[greeks.quote_datetime.str[:10]==d]
        keys=["root","expiration","strike"]
        paired=c[c.duplicated(keys)]
        def max_pairs(df):
            return int(df.groupby(keys[:2]).size().max()) if len(df) else 0
        max_all=max_pairs(paired)
        max_band=max_pairs(paired[paired.dte.between(45,90)])
        assert (max_all>=3)==bool(len(g))
        listed=0
        if row.repeat_of:
            reason="repeated chain"
        else:
            details=read_file(raw/(row.file_date+"-StockAndOptionQuoteForSPX.csv"))
            for tag,exp,*other in details[1]:
                diff=(date.fromisoformat(exp)-date.fromisoformat(d)).days
                if 42<=diff<=91:
                    _,e=normalize(tag,exp)
                    if e and 45<=(date.fromisoformat(e)-date.fromisoformat(d)).days<=90:
                        listed+=1
            if not listed:
                reason="no identified expiry in band"
            elif not (c.dte.between(45,90)&c.option_type.eq("P")).any():
                reason="no eligible put"
            elif max_band<3:
                reason="fewer than three paired strikes"
            else:
                reason="no finite put IV"
        results.append(dict(date=d,reason=reason,forward_any_expiry=int(max_all>=3),
            max_pairs_any_expiry=max_all,max_pairs_45_90=max_band,
            eligible_calls=c.option_type.eq("C").sum(),eligible_puts=c.option_type.eq("P").sum()))
df=pd.DataFrame(results)
assert len(df)==len(day)-int(day.finite_puts_45_90.gt(0).sum())
save(df,target/"maturity_gaps.csv")
print(pd.crosstab(df.date.str[:4],df.reason).to_string())
print("missing days by reason",df.groupby("reason").size().to_dict())
print("no forward after filters",df[(df.reason!="repeated chain")&df.forward_any_expiry.eq(0)].groupby([df.date.str[:7],"max_pairs_any_expiry"])[["eligible_calls","eligible_puts"]].sum().to_string())
