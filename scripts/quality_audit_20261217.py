"""V7.0 Q02. Reconcile price precision, opening slots and order exposure. No trading."""
from collections import Counter,defaultdict
import csv
from datetime import datetime,timedelta,timezone
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

import collect_quality_bars_20261217 as extra
import collect_quality_20261217 as src
import quality_daily_20261217 as q
import quality_hours_20261217 as h
import allocation_hours
import premium_study
import opening_check_20261217 as opening
import replay_batch_20261217 as batch
from replay_attribution import STORE,END,require,sha
from replay_batch_20261217 import G02,GHASH

YBATCH = '20261217T052134741886Z'
YSHA = '8859f85e7c7440bbb69a2e02f47aa033fedec9ab6ed44e3b094df965f35a4c17'
TARGET = ('513100','2026-12-01')
Q01 = STORE/'quality'/'runs'/'20261217T052800371110Z'
Q01_SHA = '80e3397c4fd2755a1ba21b21d01c7c69c94916ea77a231f31e8b93bc56a1225c'
SLOTS = tuple((datetime.strptime(opening,'%H:%M')+timedelta(minutes=i)).strftime('%H:%M')
              for opening in ('09:30','13:00') for i in range(5,121,5))


@lru_cache(maxsize=288)
def slot_end(start):
    t = datetime.strptime(start,'%H:%M:%S')
    require(t.second==0 and t.minute%5==0 and t.hour*60+t.minute<1435,'misaligned timestamp')
    return (t+timedelta(minutes=5)).strftime('%H:%M')


def first_positive(bars):
    return min((k for k,b in bars.items() if b is not None and b[4]>0),default='')


def align(raw,minutes,daily):
    """Keep exchange timestamps separate from observed positive-volume snapshots."""
    outputs,summary,detail = [],{},[]
    yahoo = q.load(YBATCH,YSHA,extra.recent(True))
    extras = defaultdict(dict)
    yf_grid = defaultdict(set)
    outside,inside = Counter(),Counter()
    for s in q.SYMS:
        for stamp,(status,b) in q.yahoo(yahoo['yahoo5_'+s],s,'5m'):
            d,end = stamp[:10],slot_end(stamp[11:])
            require('2026-11-01'<=d<=END and (s,d) in daily,'Yahoo 5m day')
            if end not in SLOTS:
                # 11:30 and lunch labels are not carried into 13:00 / the prior bar.
                outside[status] += 1
                continue
            inside[status] += 1
            yf_grid[s,d].add(end)
            if status=='valid':
                extras[s,d][end] = b
    summary.update(yahoo_in_session=dict(inside),yahoo_boundary_or_break=dict(outside))
    minute = list(q.east(raw['eastmoney1_513100'],'513100'))
    require(minute and all(ts[:10]>END for ts,_,_ in minute),'review 1m response')
    summary['excluded_1m'] = dict(count=len(minute),start=minute[0][0],end=minute[-1][0])
    em = defaultdict(dict)
    for stamp,(status,b),value in q.east(raw['eastmoney5_513100'],'513100'):
        d,k = stamp[:10],stamp[11:]
        require('2026-11-30'<=d<=END and ('513100',d) in daily and k in SLOTS
                and status in ('valid','zero'),'Eastmoney 5m day/slot')
        em['513100',d][k] = b
    require(len(em)==10 and all(tuple(z)==SLOTS for z in em.values()),'short grid')
    summary['eastmoney'] = dict(slots=sum(map(len,em.values())),
          positive=sum(b[4]>0 for a in em.values() for b in a.values()))
    edges = {s:min(d for name,d in minutes if name==s) for s in q.SYMS}
    for key,record in daily.items():
        s,d = key
        if d<'2026-01-01':
            continue
        # Exclude each truncated first day even if present.
        sina = minutes.get(key,{}) if d>edges[s] else {}
        bars = dict(sina=sina,em=em.get(key,{}),yf=extras.get(key,{}))
        result = dict(symbol=s,day=d)
        firsts = []
        for name,block in bars.items():
            first = first_positive(block)
            grid = yf_grid[key] if name=='yf' else set(block)
            active = [v for v,b in block.items() if b[4]>0]
            last = max(active,default='')
            result[name+'_slots'] = len(grid)
            result[name+'_grid48'] = grid==set(SLOTS)
            result[name+'_positive'] = len(active)
            result[name+'_first_end'] = first
            result[name+'_first_open'] = block[first][0] if first else None
            result[name+'_first_qty'] = block[first][4] if first else None
            result[name+'_last_end'] = last
            result[name+'_last_close'] = block[last][3] if last else None
            result[name+'_last_gap_ticks'] = block[last][3]-record['tx_close'] if last else None
            result[name+'_total'] = sum(b[4] for b in block.values()) if first else None
            result[name+'_minus_tx'] = result[name+'_total']-record['tx_shares'] if first else None
            if first:
                firsts.append((first,block[first][0]))
        # Observation alone is not an opening check. Compare scheduled slots in enrich().
        result.update(sources=len(firsts),
                      first_time_agree=len(firsts)>1 and len(set(v[0] for v in firsts))==1)
        outputs.append(result)
        if key not in em:
            continue
        for slot in SLOTS:
            item = dict(symbol=s,day=d,end=slot)
            for name,block in bars.items():
                item.update({name+'_'+k:v for k,v in zip(q.COLS,block.get(slot,(None,)*5))})
            item['em_minus_sina'] = (item['em_shares']-item['sina_shares']
                       if item['sina_shares'] is not None else None)
            detail.append(item)
    summary['event'] = next(a for a in outputs if (a['symbol'],a['day'])==TARGET)
    summary['by_source'] = {}
    for name in ('sina','em','yf'):
        samples = [z for z in outputs if z[name+'_slots']]
        seen = [z for z in samples if z[name+'_positive']]
        summary['by_source'][name] = dict(days=len(samples),grid48=sum(z[name+'_grid48'] for z in samples),
            positive_days=len(seen),positive48=sum(z[name+'_positive']==48 for z in seen),
            first_end=dict(Counter(z[name+'_first_end'] for z in seen)),
            last_close_diff=sum(bool(z[name+'_last_gap_ticks']) for z in seen),
            above100=sum(z[name+'_minus_tx']>100 for z in seen),
            below100=sum(z[name+'_minus_tx']< -100 for z in seen))
    for name in ('em','yf'):
        overlap = [a for a in detail if a['sina_shares'] and a[name+'_shares']]
        summary[name+'_vs_sina'] = dict(positive_pairs=len(overlap),
            ohlc=sum(all(a['sina_'+k]==a[name+'_'+k] for k in q.COLS[:4]) for a in overlap),
            within100=sum(abs(a[name+'_shares']-a['sina_shares'])<=100 for a in overlap))
    return outputs,summary,detail


def orders(daily,hours,bars):
    prior = batch.archive(G02,GHASH)
    trades,sums = [],{}
    for rule in ('B','S','V'):
        file = G02/('normal_518880'+rule+'_orders.csv')
        require(sha(file)==prior['files'][file.name],'order drift')
        with file.open(encoding='utf-8-sig',newline='') as f:
            grouped = []
            for x in csv.DictReader(f):
                s,d = key = x['symbol'],x['day']
                row = daily[key]
                qty,px = int(x['filled']),q.tick(x['open_proxy'])
                require(x['account']=='A' and x['signal_day']<d and qty and px==row['tx_open'],'proxy')
                intr,hr = bars.get(key,{}),hours.get(key,{})
                count = intr.get('sources',0)
                alert = hr.get('halt_notice',False)
                item = dict(rule=rule,symbol=s,day=d,signal_day=x['signal_day'],quantity=qty,
                     open_ticks=px,notional_ticks=abs(qty)*px,one_tick_cny=abs(qty)/1000,
                     one_tick_bp=10000/px,cost=x['cost'],old=row['old'],clear=row['clear'],
                     strict=row['strict'],conflict=row['conflict'],flags=row['flags'],
                     price_alert=bool(row['conflict']),five_sources=count,
                     a02_bar_pass=hr.get('a02_usable',False),
                     halt_check_2026=alert if hr else None,
                     resolution='5m' if count else ('60m' if hr.get('first_slot') else 'day'))
                trades.append(item)
                grouped.append(item)
        require(len(grouped)==prior['cases']['normal']['518880'+rule]['trades'],'order count')
        total = {}
        for key,subset in [('five_years',grouped),('2026',[x for x in grouped if x['day']>='2026-01-01'])]:
            counts = {}
            for field in ('old','clear','strict','price_alert','five_sources',
                          'a02_bar_pass','halt_check_2026'):
                hit = [x for x in subset if x[field]]
                counts[field] = dict(n=len(hit),cny=sum(x['notional_ticks'] for x in hit)/1000)
            total[key] = dict(count=len(subset),notional=sum(x['notional_ticks'] for x in subset)/1000,
                 one_tick_cny=sum(abs(x['quantity']) for x in subset)/1000,
                 tick_gt_2bp=sum(x['one_tick_bp']>2 for x in subset),
                 resolution=dict(Counter(x['resolution'] for x in subset)),coverage=counts)
        sums[rule] = total
    return trades,sums


def annotate_windows(trades,daily):
    """Only date overlap of same-instrument 20-session volume inputs, never causal P&L."""
    days = sorted(d for s,d in daily if s=='518880')
    position = {day:i for i,day in enumerate(days)}
    for trade in trades:
        day,s = trade['day'],trade['symbol']
        i = position[day]
        horizon = [daily[s,d] for d in days[max(0,i-20):i]]
        require(not horizon or horizon[-1]['day']==trade['signal_day'],'volume asof')
        bad = [r['day'] for r in horizon if r['tradable'] and not r['strict']]
        zeros = [r['day'] for r in horizon if r['sina']=='zero']
        trade.update(volume_days_checked=len(horizon),review_in_window='|'.join(bad),
                     sina_zero_in_window='|'.join(zeros),min_volume_cap=None)
        if s=='159985' and len(horizon)==20:
            trade['min_volume_cap'] = min(r['tx_shares'] for r in horizon)//10000*100
            require(abs(trade['quantity'])<=trade['min_volume_cap'],'auxiliary capacity')


def substitute(rows, inputs=None):
    """An identity check of a new feed pipeline, not another hypothesis test."""
    protocol = q.ROOT/'docs/v70/GoldTrend_V7.0_行情替换与窗口核对补充登记_20261217.md'
    pin = sha(protocol)
    require(pin=='f8d6a3e301a8491443fcc8b9585aece63bb7dad60de8d27b32331e9d4968aee4','substitution scope')
    if inputs is None:
        data,_,_,halts,_,digest = premium_study.evidence()
    else:
        data,_,_,_,_,halts = inputs
        digest = sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    refs = batch.verify_inputs(digest,halts)
    old = refs[0]
    new = {}
    for row in rows:
        s,d = row['symbol'],row['day']
        if not row['tradable']:
            require(d not in data[0][s] and row['em']=='absent','split gap')
            continue
        require(row['em']=='valid' and d in data[0][s] and (s,d) not in new,'unexpected source calendar')
        new[s,d] = (row['em_open']/1000,row['em_close']/1000,row['em_shares'])
    require(len(new)==6059,'incomplete replacement')
    # Copy only the per-instrument dictionaries. Frozen rows are immutable tuples.
    series = {s:prices.copy() for s,prices in data[0].items()}
    for (s,d),bar in new.items():
        series[s][d] = bar
    job = batch.ReplayBatch((series,*data[1:]),halts)
    result = dict(registration=pin,changed_source_rows=len(new),checked_files={},delta={})
    for rule in ('B','S','V'):
        metrics,tables = job.simulate(rule)
        result['checked_files'].update(batch.check_path(rule,'normal',metrics,tables,refs))
        prior = old['cases']['normal']['518880'+rule]
        result['delta'][rule] = {k:metrics[k]-prior[k] for k in batch.METRICS}
    return result


def run():
    rows,evidence,minutes,raw = q.panel()
    prior = batch.archive(Q01,Q01_SHA)
    inputs = allocation_hours.inputs()
    hs,hr = h.run(inputs)
    def index(seq):
        mapped = {(x['symbol'],x['day']):x for x in seq}
        require(len(seq)==len(mapped),'duplicate symbol-day')
        return mapped
    daily,hours = index(rows),index(hr)
    bars,bs,detail = align(raw,minutes,daily)
    by_day = index(bars)
    require(len(daily)==6060 and len(hours)==len(bars)==1140 and hours.keys()==by_day.keys(),'universe')
    trades,coverage = orders(daily,hours,by_day)
    opening_report = opening.enrich(bars,hours,trades)
    annotate_windows(trades,daily)
    identity = substitute(rows,inputs)
    require(evidence==prior['daily'] and identity==prior['replay'],'Q01 daily or substitution drift')
    folder = STORE/'quality'/'runs'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    files = {}
    for filename,items in [('daily.csv',rows),('review.csv',[r for r in rows if not r['strict']]),
                           ('hourly.csv',hr),('first_five.csv',bars),('aligned_513100.csv',detail),
                           ('orders.csv',trades)]:
        file = folder/filename
        with file.open('x',encoding='utf-8-sig',newline='') as f:
            writer = csv.DictWriter(f,fieldnames=list(items[0]),lineterminator='\n')
            writer.writeheader()
            writer.writerows(items)
        files[filename] = sha(file)
        if filename not in ('first_five.csv','orders.csv'):
            require(files[filename]==prior['files'][filename]==sha(Q01/filename),'Q01 drift '+filename)
    result = dict(version='Q02',protocol=[*q.RULES,batch.REG],asof=q.END,vintage=q.VINTAGE,source=q.INPUT_SHA,
                  manifests={q.BATCH:q.BATCH_SHA,YBATCH:YSHA},g02=GHASH,q01=Q01_SHA,
                  scripts={p.name:sha(p) for p in [Path(__file__),*(Path(module.__file__) for module in (q,h,extra,src,batch,opening))]},
                  opening=opening_report,
                  daily=evidence,hours=hs,intraday=bs,orders=coverage,replay=identity,files=files)
    with (folder/'summary.json').open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)
    print(folder,sha(folder/'summary.json'))


if __name__=='__main__':
    run()
