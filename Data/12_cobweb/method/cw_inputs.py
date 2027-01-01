"""Form independent daily reference inputs from public archives in the scratch folder."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import re
import numpy as np
import pandas as pd

root,scratch=map(Path,sys.argv[1:3])
data=root/"Data"
method=scratch/"method"
method.mkdir(exist_ok=True)
# Extract only the session flags from the holiday table.
html=(scratch/"cal.html").read_text(encoding="utf-8")
flags={d:v for d,v in re.findall(r'data-date="(..........)" data-kind="(\w+)"',html)
       if "2003"<=d<"2013"}
closed={d for d in flags if flags[d]=="holiday"}
early={d for d in flags if flags[d]=="early_close"}
assert len(early)==21 and len(closed)==92
dates=sorted(set(pd.bdate_range("2003-01-01","2012-12-31").strftime("%Y-%m-%d"))-closed)
idx=pd.read_csv(scratch/"index.csv",usecols=["Date","Close"],index_col="Date").Close.sort_index()
assert idx.index.is_unique and list(idx.loc["2003":"2012-12-31"].index)==dates
cal=idx.loc[dates].to_frame()
assert len(cal)==2517 and cal.Close.gt(0).all()
project=pd.read_csv(data/"07_index_close/GSPC_daily.csv",usecols=["Date","Close"],index_col="Date").Close.sort_index()
project=project.loc["2012":"2012-12-31"]
assert len(project)==250 and cal.loc[project.index,"Close"].eq(project).all()
cal.loc[project.index,"Close"]=project
cal["end"]=["13:15" if d in early else "16:15" for d in dates]
# The date on the export is the following session. Check the final date too.
cal["file_date"]=dates[1:]+[idx.index[idx.index.get_loc(dates[-1])+1]]
assert cal.file_date.iloc[-1]=="2013-01-02"
dx=pd.read_csv(data/"11_optionsdx/method/sessions.csv",index_col="date",dtype=str)
assert list(dx.index)==dates[-len(dx):] and (dx.close.str[:2]==cal.loc[dx.index,"end"].str[:2]).all()
cal.to_csv(method/"sessions.csv")

# Constant maturities, annual percentages. Use named tenors to avoid column drift.
mapping={"BC_1MONTH":"DGS1MO","BC_3MONTH":"DGS3MO","BC_6MONTH":"DGS6MO","BC_1YEAR":"DGS1"}
records=[]
for year in range(2002,2013):
    doc=ET.parse(scratch/f"{year}.xml")
    batch=[]
    for node in doc.iterfind(".//{*}properties"):
        fields={x.tag.split("}")[-1]:x.text for x in node}
        dt=fields["NEW_DATE"][:10]
        assert dt.startswith(str(year))
        batch.append([dt]+[float(fields.get(k) or "nan") for k in mapping])
    assert 248<=len(batch)<=255
    records+=batch
rates=pd.DataFrame(records,columns=["observation_date",*mapping.values()]).set_index("observation_date").sort_index()
assert rates.index.is_unique
# The Treasury XML omits the 3-month field on three days where FRED
# explicitly reports zero. Do not carry a previous nonzero rate into them.
zero=["2008-12-10","2008-12-18","2008-12-24"]
assert list(rates.index[rates.isna().all(axis=1)])==["2010-10-11"]
rates=rates.dropna(how="all")
assert list(rates.index[rates.DGS3MO.isna()])==zero
rates.loc[zero,"DGS3MO"]=0.0
assert not rates.isna().any().any()
dx=pd.read_csv(data/"11_optionsdx/method/rates_before_project.csv",index_col="observation_date")
orig=pd.concat([pd.read_csv(data/"03_treasury_bills"/f"{n}.csv",index_col=0,na_values=".") for n in mapping.values()],axis=1)
check=pd.concat([dx,orig.loc[:"2012-12-31"].dropna(how="all")])
baseline=rates.loc["2010":]
assert check.index.equals(baseline.index) and np.array_equal(check.values,baseline.values)
# Include a starting value for the previous available date rule.
early_rates=rates.loc["2002-12-31":"2011-11-30"]
early_rates.to_csv(method/"rates_before_project.csv")
print("Calendar",len(cal),"early closes",len(early),"official index cross-check",len(project),"overlap rates",len(check),check.size,"extended yield dates",len(early_rates))
