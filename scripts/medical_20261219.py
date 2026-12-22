"""GoldTrend V7.0 M01. Reproduce frozen historical study without network or live orders."""
import csv
from datetime import date
import json
import numpy as np
from collect_medical_20261219 import stamp
from medical_data_20261219 import (BASE, CAPITAL, START, END, ETF, FUND, PLAN_HASH, MANIFEST,
                                   require, digest, load, signal, choose, screen)

BENCH = BASE.parent/"joint_loss"/"20261218T164103470817Z"
PINS = {
    "normal": ("90f2333317ca9f4b8c44c3e160b78787541837b6aed27f1cd771dceade9636d7",
               "ff51da88279d1e50b8bc1c7077d9097b1eedc37cf9c308454b2a61d242e60ebd"),
    "expensive": ("213245fb37e1acea803128d9d4f123c75dc74163bffe9957dbe9ba1730071e79",
                  "4842345cf789f40d95caf42109fb4653a092db76d189f06aea2b9a239d4da38d")
}


def elapsed(a, b):
    return (date.fromisoformat(b)-date.fromisoformat(a)).days


def redemption(s, age):
    if age < 7:
        return .015
    if age < 30 and s == "001717":
        return .0075
    if age < 365:
        return .005
    if age < 730:
        return .0025 if s == "110023" else .003
    return 0


def costs(amount, stress):
    rate, impact = (.0003, .001) if stress else (.00015, .0002)
    return max(5, amount*rate) + amount*impact


def target(rule, days, bars, i):
    if rule == "P":
        return "512010"
    pool = FUND if rule == "F" else ETF if rule == "M" else ["512010"]
    return choose([signal(s, days, bars, i) for s in pool])


def replay(rule, days, bars, stress=False):
    first, end = days.index(START)+1, days.index(END)
    cash, nav = CAPITAL, [CAPITAL]
    held, qty, entry = "", 0, ""
    pending, due = "", -1
    events, journal, selections = [], [], []
    for i in range(first, end+1):
        day, prior = days[i], days[i-1]
        if i == first or day[:7] != prior[:7]:
            wanted = target(rule, days, bars, i-1)
            selections.append(dict(signal_day=prior, day=day, held=held, target=wanted))
            pending, due = wanted, i
        fee, side, changed = 0., "", ""
        if i == due and pending != held:
            selling = bool(held)
            s = held or pending
            side = "sell" if selling else "buy"
            b = bars[s][day]
            filled, cap = True, None
            if s in FUND:
                price = b["close"]
                if selling:
                    units = qty
                    fee = price*units*redemption(s, elapsed(entry, day))
                else:
                    budget = .3*nav[-1]
                    net = budget/(1+(.015 if stress else .0015))
                    units, fee = net/price, budget-net
            else:
                price = b["open"]
                prev = bars[s][prior]["close"]
                cap = int(min(bars[s][d]["shares"] for d in days[i-20:i])*.001/100)*100
                units = qty if selling else min(int(.3*nav[-1]/prev/100)*100,cap)
                fee = costs(price*units, stress)
                gap = price/prev-1
                filled = (0 < units <= cap and b["shares"] > 0 and
                          (gap > -.095 if selling else gap < .095 and price*units+fee <= cash))
            if filled:
                changed = s
                if selling:
                    cash += price*units-fee
                    held, qty = "", 0
                    if pending:
                        due = i+(5 if s in FUND else 1)
                else:
                    cash -= price*units+fee
                    held, qty, entry = s, units, day
            else:
                fee = 0.
            events.append(dict(day=day, signal_day=selections[-1]["signal_day"], code=s, side=side,
                               price=price, units=units, cap=cap, filled=filled, fee=fee))
        value = qty*bars[held][day]["close"] if held else 0
        require(cash >= 0 and value >= 0, day)
        nav.append(cash+value)
        journal.append(dict(day=day, nav=nav[-1], cash=cash, code=held, units=qty,
                            pnl_code=changed or held, pnl=nav[-1]-nav[-2], cost=fee))
    return np.array(nav), journal, events, selections


def stats(nav, days):
    high, peak, underwater, longest, calendar = nav[0], 0, 0, 0, 0
    for i, value in enumerate(nav[1:], 1):
        if value < high or underwater:
            calendar = max(calendar,elapsed(days[peak],days[i]))
        if value < high:
            underwater += 1
            longest = max(longest,underwater)
        else:
            high, peak, underwater = value, i, 0
    r = np.diff(np.log(nav))
    return dict(ending=float(nav[-1]), cagr=float((nav[-1]/nav[0])**(365.2425/elapsed(days[0],days[-1]))-1),
                max_drawdown=float(min(nav/np.maximum.accumulate(nav)-1)), underwater_sessions=longest,
                underwater_calendar_days=calendar, open_underwater=underwater,
                segments=[float(np.expm1(x.sum())) for x in np.array_split(r,5)])


def compare(paths, metrics, year_fraction):
    rng = np.random.default_rng(20261219)
    n = len(paths["M"])-1
    starts = rng.integers(n,size=(5000,(n+62)//63))
    samples = {}
    for rule in "PSM":
        r = np.diff(np.log(paths[rule]))
        prefix = np.r_[0.,np.cumsum(np.tile(r,2))]
        lengths = np.minimum(63,n-63*np.arange(starts.shape[1]))
        samples[rule] = np.expm1((prefix[starts+lengths]-prefix[starts]).sum(axis=1)/year_fraction)
    out = {}
    for a,b in ("MS","MP","SP"):
        m, ref = metrics["normal"][a], metrics["normal"][b]
        ci = np.quantile(samples[a]-samples[b],[.025/3,1-.025/3]).tolist()
        delta = m["cagr"]-ref["cagr"]
        high = metrics["expensive"][a]["cagr"]-metrics["expensive"][b]["cagr"]
        wins = sum(x>y for x,y in zip(m["segments"],ref["segments"]))
        passed = (delta >= .005 and m["max_drawdown"] >= max(ref["max_drawdown"],-.10)
                  and m["underwater_sessions"] <= ref["underwater_sessions"] and high > 0
                  and wins >= 3 and ci[0] > 0)
        out[a+"-"+b] = dict(cagr_delta=delta, stress_delta=high, wins=wins, ci=ci, passed=passed)
    return out


def write(path, rows):
    with path.open("x",encoding="utf-8-sig",newline="") as f:
        w = csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def benchmark(case, days):
    table = []
    for kind, pin in zip(("daily","orders"), PINS[case]):
        p = BENCH/f"{case}_BU_{kind}.csv"
        require(digest(p)==pin, kind)
        with p.open(encoding="utf-8-sig") as f:
            table.append(list(csv.DictReader(f)))
    daily, orders = table
    require([r["day"] for r in daily]==days[1:], "baseline date mismatch")
    nav = np.array([CAPITAL]+[float(r["A_nav"]) for r in daily])
    return nav, sum(float(r["A_fee"]) for r in daily), sum(float(r["filled"])!=0 for r in orders)


def main():
    days, bars, audit = load()
    window = days[days.index(START):days.index(END)+1]
    folder = BASE/"runs"/stamp()
    folder.mkdir(parents=True, exist_ok=False)
    write(folder/"screen.csv", screen(days,bars))
    metrics, paths = {}, {}
    for case in PINS:
        m = metrics[case] = {}
        b, cost, count = benchmark(case,window)
        m["B"] = dict(stats(b,window), cost=cost, trades=count)
        m["B30"] = stats(CAPITAL*np.r_[1,np.cumprod(1+.3*(b[1:]/b[:-1]-1))], window)
        for rule in "PSMF":
            nav, journal, events, selections = replay(rule,days,bars,case=="expensive")
            for kind, rows in (("daily",journal),("orders",events),("signals",selections)):
                write(folder/f"{case}_{rule}_{kind}.csv",rows)
            if case=="normal":
                paths[rule] = nav
            attrib = {s:sum(r["pnl"] for r in journal if r["pnl_code"]==s)
                      for s in sorted(set(r["pnl_code"] for r in journal)-{""})}
            require(abs(sum(attrib.values())-nav[-1]+CAPITAL)<1e-5,rule)
            m[rule] = dict(stats(nav,window), cost=sum(t["fee"] for t in events),
                           trades=sum(t["filled"] for t in events), failed=sum(not t["filled"] for t in events),
                           invested_days=sum(bool(r["code"]) for r in journal), attribution=attrib,
                           cap_binding=sum(t["cap"]==t["units"] for t in events),
                           last_signal=selections[-1])
    results = dict(protocol=PLAN_HASH, manifest=MANIFEST, audit=audit, metrics=metrics,
                   comparisons=compare(paths, metrics, elapsed(START, END)/365.2425))
    with (folder/"summary.json").open("x",encoding="utf8") as f:
        json.dump(results,f,indent=2,allow_nan=False)
    print(folder)


if __name__ == "__main__":
    main()
