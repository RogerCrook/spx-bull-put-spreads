# CHECK: a second calculation of Alprime's strategy on cobweb 2003-2011, from the prices only (its own volatility, too).
# Uses the prepared puts, including their implied volatilities and deltas. Rebuilds the selection and account separately.
# Written on 24 December 2026, in short code and not in the simple style of the other checks. It prints only counts and the largest difference.
# HOW TO RUN IT (from the main folder):  python -B checks/check_spot_second_calculation.py exp f025     (or: exp mid)
import sys, os, glob
VERSION, FILL, MARKET_NUMBER = sys.argv[1], sys.argv[2], None      # "exp" or "simple", "mid" or "f025"
TEST = MARKET_NUMBER == "test"
if TEST: MARKET_NUMBER = None
sys.argv = [sys.argv[0]]
import numpy as np, pandas as pd
F = {"mid": 0.0, "f025": 0.25}[FILL]
LOCAL = "C:/Dokumente/Masterarbeit_local/test_2003-2011/"
PERCENT = 2.0                                   # the made-up T-bill rate, percent a year

if True:
    FROM, TO, YEARS = "2003", "2012", "2003-2011"
    MONTHS = ["%d-%02d" % (y, m) for y in range(int(FROM), int(TO)) for m in range(1, 13)]
    p = pd.concat([pd.read_csv(LOCAL + "alprime/cobweb/puts/spx_%s.csv" % m, float_precision="round_trip") for m in MONTHS])
    p["date"] = p.quote_datetime.str[:10]
    daily = pd.read_csv("Data/12_cobweb/strategy_inputs/daily.csv", float_precision="round_trip"); daily = daily[(daily.date >= FROM) & (daily.date < TO)]
    days = list(daily.date); RATE = dict(zip(daily.date, daily.rate))
    closes = list(pd.read_csv("Data/12_cobweb/method/sessions.csv").set_index("Date").Close[days])
    equity = pd.read_csv("Backtests/Alprime_Strategy/work/spot/results/" + VERSION + "/equity_cobweb_" + YEARS + "_" + FILL + ".csv", float_precision="round_trip")
    counts = pd.read_csv("Backtests/Alprime_Strategy/work/spot/results/" + VERSION + "/counts_cobweb_" + YEARS + "_" + FILL + ".csv").iloc[0]

# ---- the prices: day -> (root, expiry, strike) -> row
PRICE, STRIKES = {}, {}
for d, r, e, k, dte, b, q, m, iv, dl, src in zip(p.date, p.root, p.expiration, p.strike, p.dte, p.bid, p.ask, p.mid, p.iv, p.delta, p.delta_source):
    PRICE.setdefault(d, {})[(r, e, k)] = dict(dte=dte, bid=b, ask=q, mid=m, iv=iv, delta=dl, source=src)
    if dl == dl: STRIKES.setdefault(d, {}).setdefault((r, e), []).append(k)     # dl == dl is False for an empty number
CLOSE = dict(zip(days, closes))
EARLY = {q[:10] for q in p.quote_datetime.unique() if q[11:16] == "13:15"}      # early-close days have no daily value

# ---- its own volatility of every expiry: the put nearest to the index, at most 2% away, not broken
def moved_wrong(q, o):
    w, w0 = q["ask"] - q["bid"], o["ask"] - o["bid"]
    return abs(q["iv"] - o["iv"]) > 0.03 and w > 3 * w0 and w - w0 > abs((q["bid"] + q["ask"]) / 2 - (o["bid"] + o["ask"]) / 2)
FITS, seen, was = {}, [], {}
ok = lambda q: q is not None and q["delta"] == q["delta"] and q["source"] == "forward"
for d in days:
    if d not in PRICE: continue
    S, status, found = CLOSE[d], {}, []
    for (r, e), ks in STRIKES.get(d, {}).items():
        for k in sorted(ks, key=lambda x: (abs(x - S), x)):
            if abs(k - S) > 0.02 * S: break
            q = PRICE[d][(r, e, k)]
            if not ok(q): continue
            o = PRICE[seen[-1]].get((r, e, k)) if seen else None
            if not ok(o) or was.get((r, e, k), False): o = PRICE[seen[-2]].get((r, e, k)) if len(seen) > 1 else None
            status[(r, e, k)] = ok(o) and moved_wrong(q, o)
            if not status[(r, e, k)]: found.append(dict(root=r, expiration=e, dte=q["dte"], atm_iv=q["iv"], forward=0.0)); break
    if found: FITS[d] = pd.DataFrame(found).sort_values(["dte", "root"])
    seen.append(d); was = status


def nearest(strikes, wanted):
    best = None
    for k in sorted(strikes):
        if best is None or abs(k - wanted) < abs(best - wanted): best = k
    return best


def vol30(day):                                 # rule 2: total variance between two expiries, or the nearest within 21 days
    g = FITS.get(day)
    if g is None: return None
    v = g.groupby("dte").atm_iv.mean(); x = list(v.index)
    if x[0] > 30 or x[-1] < 30:
        near = min(x, key=lambda n: abs(n - 30))
        return v[near] if abs(near - 30) <= 21 else None
    lo, hi = max(n for n in x if n <= 30), min(n for n in x if n >= 30)
    if lo == hi: return v[lo]
    w = v[lo] ** 2 * lo + (v[hi] ** 2 * hi - v[lo] ** 2 * lo) * (30 - lo) / (hi - lo)
    return np.sqrt(w / 30)


def real30(day):                                # the daily value: only with expiries on both sides of 30 days
    g = FITS.get(day)
    return None if g is None or day in EARLY or g.dte.min() > 30 or g.dte.max() < 30 else vol30(day)
thresholds, values = {}, []
for d in days:
    thresholds[d] = float(np.percentile(values[-252:], 80)) if len(values) >= 252 else np.nan
    x = real30(d)
    if x is not None: values.append(x)

C, L, pos, history, tested = 1e7, 0.0, None, [], {}
night, rows, before, n_reject, n_mid, settled = 1e7, [], None, 0, 0, 0


def broken(day, key, now, opening):
    def usable(d):
        q = PRICE.get(d, {}).get(key)
        return None if q is None or q["delta"] != q["delta"] or (opening and q["source"] == "index") else q
    q = PRICE.get(day, {}).get(key)
    if q is None or q["delta"] != q["delta"] or not history: return False
    old = usable(history[-1])
    if old is None or tested.get(key, False): old = usable(history[-2]) if len(history) > 1 else None
    bad = False
    if old:
        w, w0 = q["ask"] - q["bid"], old["ask"] - old["bid"]
        bad = abs(q["iv"] - old["iv"]) > 0.03 and w > 3 * w0 and w - w0 > abs((q["bid"] + q["ask"]) / 2 - (old["bid"] + old["ask"]) / 2)
    now[key] = bad
    return bad


def spread(day, root, expiry, k, share, S):     # the spread with the bought put `share` of the index below, or None
    global n_reject, n_mid
    sold, bought = nearest(STRIKES[day][(root, expiry)], k), nearest(STRIKES[day][(root, expiry)], k - share * S)
    if sold <= bought: return None
    x, y = PRICE[day][(root, expiry, sold)], PRICE[day][(root, expiry, bought)]
    credit = (x["mid"] - F * (x["ask"] - x["bid"]) / 2) - (y["mid"] + F * (y["ask"] - y["bid"]) / 2)
    if credit <= 0 or credit >= sold - bought: n_reject += 1; return None
    if x["mid"] - y["mid"] >= sold - bought: n_mid += 1; return None                # rule 1: also the value at mid is below the gap
    unit = y["delta"] - x["delta"]
    if unit <= 0: return None
    n = max(1, round(0.3 * C / (100 * unit * S)))
    while n > 1 and n * 100 * (sold - bought - credit) > C: n -= 1
    return dict(root=root, expiry=expiry, sold=sold, bought=bought, credit=credit, n=n, dte0=x["dte"], mark=x["mid"] - y["mid"], last=y["mid"], C=C)


def last_day(root, expiry):
    known = [d for d in days if d <= expiry]
    if expiry > days[-1]: return None
    return known[-2] if root == "SPX" or (root == "SPXW" and expiry < "2010-12-10") else known[-1]


for day in days:
    S = CLOSE[day]; now = {}; any_price = day in PRICE; reason = ""
    if any_price:
        if pos:
            ka, kb = (pos["root"], pos["expiry"], pos["sold"]), (pos["root"], pos["expiry"], pos["bought"])
            x, y = PRICE[day].get(ka), PRICE[day].get(kb)
            bad_a, bad_b = broken(day, ka, now, False), broken(day, kb, now, False)
            if y and not bad_b: pos["last"] = y["mid"]
            has = lambda q: q is not None and q["delta"] == q["delta"]
            zero = y is None and has(x) and (pos["last"] <= 0.10 or x["dte"] <= max(pos["dte0"] / 2, 10))
            if x is None: reason = "sold put"
            elif y is None and not zero: reason = "bought put"
            elif bad_a or bad_b: reason = "broken quote"
            else:
                if zero: y = dict(bid=0.0, ask=0.0, mid=0.0, delta=0.0)
                pos["mark"] = x["mid"] - y["mid"]
                if has(x) and has(y):
                    delta = 100 * pos["n"] * (y["delta"] - x["delta"]) * S / pos["C"]
                    if delta >= 0.40 or delta <= 0.20 or x["dte"] <= max(pos["dte0"] / 2, 10):
                        cost = (x["mid"] + F * (x["ask"] - x["bid"]) / 2) - (y["mid"] - F * (y["ask"] - y["bid"]) / 2)
                        pnl = 100 * pos["n"] * (pos["credit"] - cost)
                        C += pnl; L = -pnl if pnl < 0 else max(L - pnl, 0.0); pos = None
        if pos is None:
            v = vol30(day)
            if v is not None:
                cut = thresholds[day]; shortest = 60 if cut == cut and v > cut else 30
                for r, e, dte, fw, sg in zip(*[FITS[day][n] for n in ["root", "expiration", "dte", "forward", "atm_iv"]]):
                    if dte < shortest or dte > 90 or (r, e) not in STRIKES.get(day, {}): continue
                    k = S * np.exp(-sg * np.sqrt(dte / 365)) if VERSION == "exp" else S * (1 - sg * np.sqrt(dte / 365))
                    new = spread(day, r, e, k, 0.0676, S)
                    if new is None: continue
                    if L > 0:                    # after a loss: a wider gap, until the premium is higher by L
                        need = 100 * new["n"] * new["credit"] + L
                        share = 0.0676
                        while share < 0.135 - 1e-9:
                            share = round(min(share + 0.0025, 0.135), 6)
                            wider = spread(day, r, e, k, share, S)
                            if wider is None: continue
                            new = wider
                            if 100 * new["n"] * new["credit"] >= need: break
                    if not (broken(day, (r, e, new["sold"]), now, True) | broken(day, (r, e, new["bought"]), now, True)): pos = new
                    break
        history = (history + [day])[-2:]; tested = now
    elif pos: reason = "no prices"
    if pos and last_day(pos["root"], pos["expiry"]) == day:                     # rule 13, at the end of the day
        pnl = 100 * pos["n"] * (pos["credit"] - max(pos["sold"] - S, 0) + max(pos["bought"] - S, 0))
        C += pnl; L = -pnl if pnl < 0 else max(L - pnl, 0.0); pos = None; settled += 1; reason = ""
    if before: C += night * (np.exp(RATE[day] * (pd.Timestamp(day) - pd.Timestamp(before)).days / 365) - 1)
    night, before = C, day
    rows.append((C + (100 * pos["n"] * (pos["credit"] - pos["mark"]) if pos else 0.0), reason if pos else ""))

mine = np.array([r[0] for r in rows]); theirs = 1e7 + equity.total_pnl.values
reasons = sum(x != y for x, y in zip([r[1] for r in rows], equity.why_missing.fillna("")))
gap = np.abs(mine - theirs)
print(FILL, MARKET_NUMBER or "cobweb " + YEARS, "|", len(days), "days | positions", int(counts["positions_opened"]), "| settled", settled, int(counts["settled"]),
      "| refused credits", n_reject, int(counts["credit_rejected"]), "| refused at mid", n_mid, int(counts["mid_rejected"]), "| largest difference", round(gap.max(), 6), "dollars | days off by more than a cent:",
      int((gap > 0.01).sum()), "| other reasons:", reasons, "| first day off:", days[int(np.argmax(gap > 0.01))] if (gap > 0.01).any() else "none")
