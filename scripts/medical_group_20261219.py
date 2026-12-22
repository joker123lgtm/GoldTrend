"""V7.0 M02. Research only, one isolated cash ledger per rule. No network."""
import json
import re
from statistics import mean, stdev
import numpy as np

from medical_data_20261219 import (ROOT, BASE, START, END, CAPITAL, RECEIPTS, MANIFEST, ETF, STOCK,
                                   FUND, require, digest, load, signal)
import medical_20261219 as m01

PROTOCOL = ROOT/"docs/v70/GoldTrend_V7.0_医药策略组登记_20261219.md"
PIN = "d0426ae8c07936bfd67f1b4800661299933d5c6fc1b6b1c21b9a7697433faf38"
RULES = dict(P="医药持有", S="单只择时", M="原轮动", A="均线强度", H="板块共振",
             R="风险调整排名", V="总波动控仓", D="下行波动控仓",
             F="原基金轮动", L="基金低换手", M5="小额ETF", G="股票动量", X="股票风险调整")
PAIRS = ("AM","HM","RM","VM","DV","DM","LF","XG")


def enrich(days, bars, folder=RECEIPTS):
    audit = {}
    for s in STOCK:
        require(list(bars[s]) == days, s+" calendar")
        data = (folder/f"div{s}.raw").read_bytes().decode("gb18030", "replace")
        page = " ".join(re.sub("<[^>]*>", " ", data).split())
        rows = re.findall(r"(\d{4}-\d\d-\d\d) ([\d.]+) ([\d.]+) ([\d.]+) 实施 ([\d-]{10}) ([\d-]{10})",page)
        payouts = {}
        for notice, gift, rights, amount, ex, record in rows:
            if days[0] <= ex <= days[-1]:
                require(ex in days and ex not in payouts and notice <= record == days[days.index(ex)-1]
                        and float(gift)==float(rights)==0, (s,ex))
                payouts[ex] = float(amount)/10
        require(payouts, s+" missing actions")
        if folder == RECEIPTS:
            require(len(payouts)=={"600276":5,"600436":8,"603259":7}[s], s)
        overlap = json.loads((folder/f"sina{s}.raw").read_bytes())
        for x in overlap:
            require(all(float(x[k])==bars[s][x["day"]][k] for k in ("open","close","high","low")),s)
        audit[s] = dict(actions=payouts, sina_days=len(overlap))
        prev, index = bars[s][days[0]]["close"], 1.
        for day in days:
            b = bars[s][day]
            b["div"] = payouts.get(day,0.)
            gross = (b["close"]+b["div"])/prev
            require(.89 < gross < 1.11, (s,day))
            index *= gross
            b["tr"] = index
            prev = b["close"]
    return audit


def features(days, bars, i):
    require(i>=99,"warmup")
    rows = {}
    for s in ETF | STOCK | FUND:
        hist = [bars[s][d] for d in days[i-99:i+1]]
        p = [b["tr" if s in STOCK else "close"] for b in hist]
        r = [y/x-1 for x,y in zip(p[-61:-1],p[-60:])]
        liq = s in FUND or min(b["amount"] for b in hist[-20:])>=1e7
        mom = p[-1]/p[-64]-1
        vol = stdev(r)*252**.5
        down = (504*mean(min(x,0.)**2 for x in r))**.5
        rows[s] = dict(code=s, day=days[i], price=hist[-1]["close"], mom=mom, vol=vol,
                       down=down, adjusted=mom/max(vol,1e-6), spread=mean(p[-20:])/mean(p[-60:])-1,
                       liquid=liq, eligible=liq and p[-1]>mean(p) and mom>0)
        if s not in STOCK:
            require(rows[s]["eligible"]==signal(s,days,bars,i)["eligible"],s)
    return rows


def fee(s, day, price, units, sell, case):
    gross = price*units
    cost = m01.costs(gross,case=="expensive")
    if case=="tick":
        cost = max(5,gross*.00015)+units*(.01 if s in STOCK else .001)
    if s in STOCK:
        cost += gross*.00002
        if sell:
            cost += gross*(.001 if day<"2023-08-28" else .0005)
    return cost


def select(rule, f, held="", nav=CAPITAL, case="normal"):
    pool = [s for s in ETF if f[s]["eligible"]]
    weight = .05 if rule in ("M5","G","X") else .30
    field = "mom"
    if rule=="P":
        return "512010", weight
    if rule=="S":
        pool = [s for s in pool if s=="512010"]
    if rule=="A":
        pool = [s for s in ETF if f[s]["liquid"] and f[s]["spread"]>0]
        field = "spread"
    if rule=="H" and len(pool)<2:
        pool = []
    if rule in ("F","L"):
        pool = [s for s in FUND if f[s]["eligible"]]
        if rule=="L" and held in pool:
            return held,weight
    if rule in ("G","X") and pool:
        pool = [s for s in STOCK if f[s]["eligible"] and
                f[s]["price"]*100+fee(s,f[s]["day"],f[s]["price"],100,False,case)<=nav*weight]
    if rule in ("R","X"):
        field = "adjusted"
    if not pool:
        return "",0.
    s = min(pool,key=lambda k:(-f[k][field],k))
    if rule in ("V","D"):
        risk = f[s]["vol" if rule=="V" else "down"]
        weight = min(weight,.06/risk) if risk else weight
    return s,weight


def exchange_order(s, bars, days, i, position, budget, cash, case):
    day = days[i]
    prev, b = bars[s][days[i-1]]["close"], bars[s][day]
    cap = int(min(bars[s][d]["shares"] for d in days[i-20:i])*.001/100)*100
    target = int(budget/prev/100)*100
    if s in STOCK:
        while target and target*prev+fee(s,day,prev,target,False,case)>budget:
            target -= 100
    selling = target < position
    units = position-target if selling else min(target-position,cap)
    price = b["open"]
    cost = fee(s,day,price,units,selling,case)
    gap = price/(prev-b.get("div",0))-1
    reason = ""
    if not units or units>cap or b["shares"]<=0:
        reason = "size"
    elif (gap<=-.095 if selling else gap>=.095):
        reason = "gap"
    elif not selling and price*units+cost > (min(budget,cash) if s in STOCK else cash):
        reason = "budget"
    return selling,price,units,cost,reason,cap


def replay(rule, days, bars, inputs, case="normal"):
    start, stop = days.index(START)+1, days.index(END)
    nav, cash, held, qty, entry = [CAPITAL], CAPITAL, "", 0, ""
    events, journal, plans = [], [], []
    due, dividends = -1, 0.
    for i in range(start,stop+1):
        day, prior = days[i], days[i-1]
        if i==start or day[:7]!=prior[:7]:
            wanted, weight = select(rule,inputs[prior],held,nav[-1],case)
            actual = qty*bars[held][prior]["close"]/nav[-1] if held else 0.
            resize = rule in ("V","D") and held and held==wanted and abs(actual-weight)>=.05
            due = i if wanted!=held or resize else -1
            plans.append(dict(signal_day=prior,day=day,held=held,target=wanted,weight=weight,
                              actual=actual,order=due==i))
        div = qty*bars[held][day]["div"] if held in STOCK else 0.
        dividends += div*.8
        source, cost = held, 0.
        if i==due:
            s = held or wanted
            budget = weight*nav[-1] if s==wanted else 0.
            if s in FUND:
                sell, price, reason, cap = bool(held), bars[s][day]["close"], "", None
                if sell:
                    units = qty
                    charge = units*price*m01.redemption(s,m01.elapsed(entry,day))
                else:
                    net = budget/(1+(.015 if case=="expensive" else .0015))
                    units,charge = net/price,budget-net
            else:
                sell,price,units,charge,reason,cap = exchange_order(s,bars,days,i,qty,budget,cash,case)
            if not reason:
                source, cost = s, charge
                if sell:
                    cash += units*price-cost
                    qty -= units
                    if not qty:
                        held = ""
                        if wanted and wanted!=s:
                            due = i+(5 if s in FUND else 1)
                else:
                    cash -= units*price+cost
                    qty += units
                    held,entry = s,day
            events.append(dict(signal_day=plans[-1]["signal_day"],day=day,code=s,
                               side="sell" if sell else "buy",price=price,units=units,cap=cap,
                               filled=not reason,reason=reason,fee=cost))
        value = qty*bars[held][day]["close"] if held else 0.
        require(cash>=0 and qty>=0 and bool(held)==bool(qty), (day,rule))
        nav.append(cash+value+dividends)
        journal.append(dict(day=day,nav=nav[-1],cash=cash,code=held,units=qty,invested=value/nav[-1],
                            div=div,reserve=div*.2,div_balance=dividends,pnl_code=source,
                            pnl=nav[-1]-nav[-2],cost=cost))
    return np.array(nav),journal,events,plans


def frozen():
    require(digest(PROTOCOL)==PIN,"registration changed")
    days,bars,audit = load()
    audit["stock_check"] = enrich(days,bars)
    features_by_day = {d:features(days,bars,i) for i,d in enumerate(days[:-1])
                       if START<=d<END and (d==START or d[:7]!=days[i+1][:7])}
    return days,bars,features_by_day,audit
