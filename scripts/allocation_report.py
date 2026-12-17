"""V7.0 A01, 20261215. Score immutable, reconciled allocation replays."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
import json
from math import expm1, fsum, log1p, sqrt
from pathlib import Path
from statistics import mean, median, stdev

import allocation_blocks as blocks
import allocation_replay as ar
import replay_attribution as r
from replay_attribution import check, require

PAIRS = tuple((k,'B') for k in ar.RULES[1:]) + (('D','S'),('E','K'),('H','K'))
SPANS = (('2018','2021'),('2022','2024'),('2025','2026'))
YEARS = r.elapsed(r.ANCHOR,r.END)/r.YEAR


def read(path):
    with path.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def rolling(days, values, months):
    # Last observed day of each *completed* month, including the anchor.
    ends = {d[:7]:(d,v) for d,v in zip(days,values) if d[:7] < days[-1][:7]}
    num = [int(k[:4])*12+int(k[5:]) for k in ends]
    require(num==list(range(num[0],num[-1]+1)), 'calendar gap')
    levels = list(ends.values())
    windows = [(b/a-1, start, end) for (start,a),(end,b) in zip(levels,levels[months:])]
    worst,start,end = min(windows)
    return dict(n=len(windows),worst=worst,start=start,end=end,median=median(x[0] for x in windows))


def diagnostics(days, values):
    require(len(days)==len(values) and days==sorted(set(days)), 'nonunique dates or values')
    years = sorted({d[:4] for d in days[1:]})
    returns = [b/a-1 for a,b in zip(values,values[1:])]
    calendar = [r.elapsed(a,b) for a,b in zip(days,days[1:])]
    def sample(labels):
        ix = [i for i,d in enumerate(days[1:]) if d[:4] in labels]
        return expm1(fsum(log1p(returns[i]) for i in ix)*r.YEAR/sum(calendar[i] for i in ix))
    h = max(values)
    peak = max(d for d,v in zip(days,values) if v==h)
    top, high_date, mdd = values[0],days[0],0
    start = bottom = days[0]
    for d,x in zip(days,values):
        if x>=top:
            top,high_date = x,d
        if x/top-1 < mdd:
            start,bottom,mdd = high_date,d,x/top-1
    high = values[days.index(start)]
    recovery = next((d for d,v in zip(days,values) if d>=bottom and v>=high),None)
    return dict(vol=stdev(returns)*sqrt(252), current_underwater=r.elapsed(peak,days[-1]),
                peak=start,trough=bottom,recovered=recovery,
                months12=rolling(days,values,12),months36=rolling(days,values,36),
                segments={a+'-'+b:sample([y for y in years if a<=y<=b]) for a,b in SPANS},
                without={y:sample(set(years)-{y}) for y in years})


def attribution(daily,orders,years):
    """Exact log linking of gross asset and negative trading-cost contributions to CAGR."""
    fees = defaultdict(float)
    for t in orders:
        fees[t['day'],t['symbol']] += float(t['cost'])
    prior = r.CAPITAL
    terms = defaultdict(list)
    for row in daily:
        day = row['day']
        now = float(row['A_nav'])
        ret = (now-prior)/prior
        factor = (log1p(ret)/ret if ret else 1.)/prior
        cost = float(row['A_fee'])
        check(fsum(fees[day,s] for s in r.SYMBOLS),cost,'daily fees')
        terms['expenses'].append(-cost*factor)
        for s in r.SYMBOLS:
            terms[s].append((float(row['A_pnl_'+s])+fees[day,s])*factor)
        prior = now
    total = log1p((prior-r.CAPITAL)/r.CAPITAL)
    scale = expm1(total/years)/total if total else 1/years
    result = {s:fsum(v)*scale for s,v in terms.items()}
    check(fsum(result.values()),expm1(total/years),'compound attribution')
    return result


def summarize(path, record, days):
    require(set(record['files'])=={'signals.csv','orders.csv','daily.csv'},'missing path file')
    for name,digest in record['files'].items():
        require(r.sha(path/name)==digest,'modified file '+str(path/name))
    daily,orders,signals = [read(path/(k+'.csv')) for k in ('daily','orders','signals')]
    require([d['day'] for d in daily]==days[1:] and [s['signal'] for s in signals]==days[:-1],
            'misaligned days')
    values = [r.CAPITAL]+[float(row['A_nav']) for row in daily]
    m = record['metrics'].copy()
    check((values[-1]/r.CAPITAL)**(1/YEARS)-1,m['cagr'],'CAGR')
    m.update(diagnostics(days,values))
    m['attribution'] = attribution(daily,orders,YEARS)
    m['notional'] = fsum(abs(int(t['filled']))*float(t['open_proxy']) for t in orders)
    m['unfilled'] = sum(int(t['filled'])==0 for t in orders)
    require(len(orders)==m['trades']+m['unfilled'],'fill count')
    def col(k):
        return [float(row[k]) for row in signals]
    shares = col('gold_share')
    m.update(gold_min=min(shares),gold_max=max(shares),gold_mad=mean(abs(v-.5) for v in shares),
             transfers=sum(abs(x)>1e-6 for x in col('transfer')),transferred=fsum(map(abs,col('transfer'))),
             mean_budget=mean(col('budget')),mean_target=mean(col('target_risk')),
             capped=sum(s<1-1e-10 for s in col('scale')),
             mean_shortfall=mean(b-t for b,t in zip(col('budget'),col('target_risk'))),
             excess_weight_days=sum(g+n>1+1e-10 for g,n in zip(col('wg'),col('wn'))),
             mean_projected_weight=mean(col('wg'))+mean(col('wn')))
    return m,values


def decompose(metrics):
    b,e,h,k = [metrics[key]['cagr'] for key in 'BEHK']
    timing = ((e-k)+(b-h))/2
    tilt = ((h-k)+(b-e))/2
    check(timing+tilt,b-k,'factorial decomposition')
    return dict(level=timing,tilt=tilt,total=b-k)


def compare(left,right):
    result = {k:left[k]-right[k] for k in ('cagr','mdd','max_underwater','vol','trades','cost','ending')}
    for field in ('segments','without','attribution'):
        result[field] = {k:v-right[field][k] for k,v in left[field].items()}
    check(fsum(result['attribution'].values()),result['cagr'],'gap attribution')
    return result


def gates(key,results,diffs,ci):
    pair = key+'-B'
    change = diffs[pair]
    simple = {'D':'S','E':'K','H':'K'}.get(key)
    tests = dict(material=change['cagr']>=.002,drawdown=change['mdd']>=-.005,
                 underwater=change['max_underwater']<=30,vol=change['vol']<=.005,
                 stress=all(m[key]['cagr']>m['B']['cagr'] for s,m in results.items() if s!='normal'),
                 segments=sum(x>0 for x in change['segments'].values())>=2,
                 without=min(change['without'].values())>0)
    if simple:
        tests['simple'] = diffs[key+'-'+simple]['cagr']>0
    return dict(checks=tests,economic=all(tests.values()),statistical=ci['63'][pair][0]>0)


def run(stamp):
    datetime.strptime(stamp,'%Y%m%dT%H%M%S%fZ')
    folder = ar.OUT/stamp
    manifest = json.loads((folder/'manifest.json').read_bytes())
    require(r.sha(ar.PROTOCOL)==manifest['protocol']==ar.PIN and
            r.sha(Path(ar.__file__))==manifest['engine'] and
            r.sha(Path(r.__file__))==manifest['replay'] and
            r.sha(Path(ar.p.__file__))==manifest['source'], 'review version mismatch')
    days = [r.ANCHOR]+[x['day'] for x in read(folder/'normal_B/daily.csv')]
    require(len(days)==2171 and days[-1]==r.END,'unexpected horizon')
    results,paths = {},{}
    for scenario in ar.p.SCENARIOS:
        results[scenario] = {}
        for rule in ar.RULES:
            key = scenario+'_'+rule
            metrics,values = summarize(folder/key,manifest['paths'][key],days)
            results[scenario][rule] = metrics
            if scenario=='normal':
                paths[rule] = values
    base = results['normal']
    ci = blocks.intervals(paths,YEARS,PAIRS)
    diffs = {a+'-'+b:compare(base[a],base[b]) for a,b in PAIRS}
    verdict = {key:gates(key,results,diffs,ci) for key in ar.RULES[1:]}
    result = dict(manifest=r.sha(folder/'manifest.json'),report=r.sha(Path(__file__)),
                  blocks=r.sha(Path(blocks.__file__)),results=results,differences=diffs,
                  intervals=ci,attribution={k:decompose(v) for k,v in results.items()},gates=verdict)
    out = folder/datetime.now(timezone.utc).strftime('score_%Y%m%dT%H%M%S%fZ.json')
    with out.open('x',encoding='utf8') as f:
        json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(out)
    for k,v in verdict.items():
        print(k, 'economic',v['economic'],'statistical',v['statistical'],
              'failed',','.join(t for t,ok in v['checks'].items() if not ok))


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('run_id')
    run(cli.parse_args().run_id)
