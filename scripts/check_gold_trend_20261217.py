"""V7.0 G02 20261217. Read-only checks and drawdown diagnostics from archived CSVs."""
import csv
from datetime import date
from hashlib import sha256
import json
from math import ceil, fsum
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT/'local_audit'/'gold_trend'/'20261217T042346817068Z'
DIGEST = '4270916d227087b268929c7167990bf6af6a12cde13bd7ea477a17f83fd28ef1'


def require(ok,message):
    if not ok:
        raise ValueError(message)


def read(file):
    with file.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def longest(rows,start):
    peak,high,prev = start,100000.,False
    worst = 0,start,start
    for row in rows:
        nav,day = float(row['A_nav']),row['day']
        if nav<high or prev:
            span = (date.fromisoformat(day)-date.fromisoformat(peak)).days
            worst = max(worst,(span,peak,day))
        prev = nav<high
        if nav>=high:
            high,peak = nav,day
    return worst


def phase(rows,start,end):
    nav = {z['day']:float(z['A_nav']) for z in rows}
    gold = fsum(float(z['A_pnl_518880']) for z in rows if start<z['day']<=end)
    return round(100*(nav[end]/nav[start]-1),4),round(100*gold/nav[start],4)


def verify(folder=RUN):
    raw = (folder/'summary.json').read_bytes()
    require(sha256(raw).hexdigest()==DIGEST,'not the archived G02 summary')
    x = json.loads(raw)
    require(len(x['files'])==102,'wrong number of tables')
    for filename,digest in x['files'].items():
        require(sha256((folder/filename).read_bytes()).hexdigest()==digest,filename)
    report,tracked = {},{}
    totals = dict(paths=0,rows=0,orders=0,odd_fills=0,blocked_requests=0,ex_requests=0)
    for scenario,models in x['cases'].items():
        start = '2017-12-29' if scenario=='legacy' else '2021-12-10'
        for model,fields in models.items():
            asset,name = model[:-1],scenario+'_'+model
            rows,signals,orders = [read(folder/(name+'_'+s+'.csv')) for s in ['daily','signals','orders']]
            require([start]+[z['day'] for z in rows[:-1]]==[z['day'] for z in signals],name)
            totals['paths'] += 1
            totals['rows'] += len(rows)
            totals['orders'] += len(orders)
            tracked[name] = [(z['day'],z['requested'],z['filled'],z['open_proxy'],z['cost'])
                             for z in orders if z['symbol']=='513100']
            trades = {}
            for t in orders:
                if t['symbol']==asset:
                    d = t['day']
                    require(d not in trades and d>t['signal_day'],name+' '+d)
                    trades[d] = t
            held,prev = 0,100000.
            for row,signal in zip(rows,signals):
                day = row['day']
                pnl = fsum(float(val) for key,val in row.items() if key.startswith('A_pnl_'))
                nav = float(row['A_nav'])
                require(abs(pnl+prev-nav)<1e-6 and day>signal['day'],name+' '+day)
                prev = nav
                if asset=='159934' and day=='2025-09-22':
                    held = ceil(held*.948126035)
                    totals['ex_requests'] += int(day in trades)
                if day in trades:
                    t = trades.pop(day)
                    want,done = int(t['requested']),int(t['filled'])
                    require(t['signal_day']==signal['day'] and done in (0,want),day)
                    require(want%100==0 or (want<0 and (held+want)%100==0),day)
                    totals['odd_fills'] += int(done%100!=0)
                    if asset=='159934' and day in x['alternative']['blocked']:
                        require(not done,day)
                        totals['blocked_requests'] += 1
                    held += done
                require(held==int(row['A_q_'+asset]) and held>=0,name+' '+day)
            span = longest(rows,start)
            require(not trades and span[0]==fields['max_underwater'],name)
            if scenario=='normal':
                report[model] = dict(longest=span)
                if asset=='518880':
                    # Post-hoc, same dates for all three rules. Never used to rank a new variant.
                    for rule in ('518880B','518880V'):
                        draw = models[rule]['drawdown']
                        for a,b in (('peak','low'),('low','end')):
                            begin,end = draw[a],draw[b]
                            report[model][begin+'..'+end] = phase(rows,begin,end)
        if scenario!='legacy':
            for symbol in ('518880','159934'):
                base = scenario+'_'+symbol
                require(tracked[base+'B']==tracked[base+'S']==tracked[base+'V'],base+' NAS orders')
    return dict(totals=totals,normal=report)


if __name__=='__main__':
    print(json.dumps(verify(),indent=2))
