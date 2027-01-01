"""Read daily SPX thinkBack files locally. Do not print rows or quotes."""
import csv
import io
import re
import hashlib
from pathlib import Path
from functools import lru_cache
from datetime import datetime
from collections import Counter
import math

@lru_cache(None)
def as_date(label):
    try:
        return datetime.strptime(label.strip(), "%d %b %y").date().isoformat()
    except ValueError:
        return None

def number(value):
    try:
        return float(value.replace(",",""))
    except ValueError:
        return math.nan

def read_file(path):
    raw = path.read_bytes()
    lines = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    # Use only headers to identify columns. A stock quote and separate
    # expiration sections precede the call and put data.
    errors = Counter()
    if lines[3][0]!="Last":
        errors["stock_header"]+=1
    date = path.name[:10]
    if datetime.strptime(date,"%Y-%m-%d").strftime("%#m/%#d/%y ") not in lines[0][0]:
        errors["header_date"]+=1
    underlying = number(lines[4][0])
    rows = []
    tag = None
    ready = False
    for row in lines[5:]:
        if len(row)==1 and "(" in row[0]:
            tag = " ".join(re.findall(r"\(([a-zA-Z]+)\)",row[0])) or "regular"
            ready = False
        if len(row)<19:
            if len(row)>1 and any(row):
                errors["short_fields"]+=1
            continue
        if row[16]=="Strike":
            ready = row[13:19]==["Bid","Ask","Exp","Strike","Bid","Ask"]
            if not ready:
                errors["columns"]+=1
            continue
        if not ready or not tag:
            errors["section"]+=1
            continue
        expiry = as_date(row[15])
        strike = number(row[16])
        if not expiry or not math.isfinite(strike):
            errors["missing_key"]+=1
            continue
        rows.append((tag,expiry,strike,number(row[13]),number(row[14]),number(row[17]),number(row[18])))
    return underlying,rows,hashlib.sha256(raw).hexdigest(),errors

def fingerprint(rows):
    # Ignore the section title and row order. Compare all strikes, dates,
    # and both books. A repeated underlying value alone is insufficient.
    return hashlib.sha256(str(sorted(r[1:] for r in rows)).encode()).hexdigest()
