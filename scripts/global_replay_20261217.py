"""GoldTrend V7.0 G01, 20261217. Frozen five-year ablation. No live access."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import importlib.util
import json
from math import expm1, fsum, log, sqrt
from pathlib import Path
from statistics import stdev

import allocation_blocks as blocks
import allocation_replay as a
import premium_study as p
import replay_attribution as r
from replay_attribution import check, require, sha

START = '2021-12-10'
YEARS = r.elapsed(START,r.END)/r.YEAR
OUT = r.STORE/'global'/'replay'
A01 = a.OUT/'20261215T141116198087Z'
PROTOCOL = r.ROOT/'docs/v70/GoldTrend_V7.0_五年跨市场研究登记_20261217.md'
REG = '8caf0cef6821accb3bf833b88a4f368e349db8248bf15b7969e16cef09eb984b'
PRIOR = '84bc87852e29ac9c487ec9b60942e106d13f52e0c986e3e7c745b72bc34c5eb5'
PAIRS = (('B','F'),('B','K'))


def windows(days):
    ends = [max(i for i,d in enumerate(days) if d<=str(y)+'-12-11') for y in range(2021,2027)]
    require(ends[0]==0 and ends[-1]==len(days)-1 and len(set(ends))==6, 'boundary dates')
    return list(zip(ends,ends[1:]))


def slices(days,nav):
    """Returns of the actual path, plus leave-one-period-out CAGR without rebalancing."""
    require(len(days)==len(nav) and days==sorted(set(days)), 'alignment')
    result = {}
    for i,j in windows(days):
        growth = nav[j]/nav[i]
        duration = r.elapsed(days[i],days[j])
        rest = r.elapsed(days[0],days[-1])-duration
        result[days[j]] = dict(start=days[i],days=duration,ret=growth-1,
            without=expm1(log((nav[-1]/nav[0])/growth)*r.YEAR/rest))
    check(fsum(log(1+q['ret']) for q in result.values()),log(nav[-1]/nav[0]),'linked intervals')
    return result


def replay_module():
    # Load the already checked offline replay code in a separate namespace.
    spec = importlib.util.spec_from_file_location('g01_arithmetic',r.__file__)
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    api.ANCHOR = START
    return api


def setup(model,rule):
    require(rule in ('B','F','K'),'unknown strategy')
    if rule=='K':
        a.instrument(model,'K',None)
    original = model.targets
    if rule=='F':
        def no_policy(hist,changes,turn):
            return original(hist,{},turn)
        model.targets = no_policy
    traces = []
    planned = model.planned

    def observe(hist,state,changes,turn,ex):
        plan = planned(hist,state,changes,turn,ex)
        s = plan['signal']
        traces.append(dict(day=plan['source'],weak=s['weak'],bp=s['fed_bp'],
                           gold=s['target'][0],nas=s['target'][1]))
        return plan

    model.planned = observe
    return traces


def simulate(api,data,halts,rule,scenario,days):
    model = api.engine(stress=scenario in ('expensive','both'))
    trace = setup(model,rule)
    denied = {('513100',d) for d in halts} if scenario in ('halt','both') else set()
    rows,orders = api.replay(model,*data,blocked=denied)
    orders = [t for t in orders if t['account']=='A']
    require([x['day'] for x in rows]==days[1:] and [x['day'] for x in trace]==days[:-1], 'date misalignment')
    m = api.metrics(rows,orders,'A')
    values = [r.CAPITAL]+[x['A_nav'] for x in rows]
    m = {k:v for k,v in m.items() if not k.startswith('return_')}
    high = max(values)
    last_peak = max(i for i,v in enumerate(values) if v==high)
    m.update(vol=stdev(b/a-1 for a,b in zip(values,values[1:]))*sqrt(252),
             unfilled=len(orders)-m['trades'],pending_days=r.elapsed(days[last_peak],r.END),
             segments=slices(days,values))
    check(m['cagr'],(values[-1]/values[0])**(1/YEARS)-1,'CAGR')
    return m,values,rows,orders,trace


def effects(base,plain,days,changes):
    """A single policy cycle can give many active days, even across several spells."""
    require(len(base)==len(plain)==len(days)-1,'effect calendar')
    cycles,prev,regime = {},0,None
    for d,v in sorted(changes.items()):
        if v*prev<=0:
            regime = d
        cycles[d] = regime
        prev = v
    events=[]
    for i,(b,f) in enumerate(zip(base,plain)):
        require(b['day']==f['day']==days[i] and b['weak']==f['weak'] and f['bp']==0,'mechanism')
        check(b['gold'],f['gold'],'gold target')
        active = b['weak'] and b['bp']>0
        check(b['nas'],f['nas']*(.5 if active else 1.),'policy condition')
        if not active:
            continue
        cycle = cycles[max(d for d,v in changes.items() if d<=days[i] and v>0)]
        if not events or events[-1]['last_execution']!=days[i] or events[-1]['cycle_start']!=cycle:
            events.append(dict(cycle_start=cycle,first_signal=days[i],first_execution=days[i+1],sessions=0))
        events[-1].update(last_signal=days[i],last_execution=days[i+1])
        events[-1]['sessions'] += 1
    return events


def delta(b,c):
    raw = {k:b[k]-c[k] for k in ('cagr','mdd','max_underwater','vol','cost','trades','ending')}
    for key in ('ret','without'):
        raw[key] = {d:x[key]-c['segments'][d][key] for d,x in b['segments'].items()}
    return raw


def verdict(name,deltas,ci,cycles):
    q = deltas['normal'][name]
    tests = dict(net=q['cagr']>=.002,depth=q['mdd']>=-.005,recovery=q['max_underwater']<=30,
                 volatility=q['vol']<=.005,stress=all(deltas[s][name]['cagr']>0 for s in p.SCENARIOS[1:]),
                 breadth=sum(x>0 for x in q['ret'].values())>=3,
                 leave_out=min(q['without'].values())>0,interval=ci['63'][name][0]>0,
                 cycles=cycles>1)
    # Multiple cycles would be necessary, not sufficient, for independence.
    return dict(tests=tests,passed=all(tests.values()))


def continuation(frozen,days):
    out = {}
    for k in 'BK':
        name = 'normal_'+k
        path = A01/name/'daily.csv'
        require(sha(path)==frozen['paths'][name]['files']['daily.csv'],'A01 daily')
        with path.open(encoding='utf-8-sig') as f:
            nav = {x['day']:float(x['A_nav']) for x in csv.DictReader(f) if x['day']>=START}
        require(list(nav)==days,'A01 dates')
        out[k] = (nav[r.END]/nav[START])**(1/YEARS)-1
    return out


def run():
    require(sha(PROTOCOL)==REG and sha(A01/'manifest.json')==PRIOR,'input pins')
    prior = json.loads((A01/'manifest.json').read_bytes())
    data,_,_,halts,_,digest = p.evidence()
    require(sha(Path(a.__file__))==prior['engine'] and sha(Path(r.__file__))==prior['replay']
            and digest==prior['inputs'] and sorted(halts)==prior['halts'],'frozen inputs')
    api = replay_module()
    days = [d for d in data[0]['518880'] if d>=START]
    require(days[0]==START and days[-1]==r.END and len(days)==1213, 'five-year sessions')
    path = OUT/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path.mkdir(parents=True,exist_ok=False)
    print(path,flush=True)
    cases,deltas,paths,files = {},{},{},{}
    for s in p.SCENARIOS:
        results,traces = {},{}
        for key in ('B','F','K'):
            metric,nav,rows,orders,trace = simulate(api,data,halts,key,s,days)
            results[key] = metric
            traces[key] = trace
            if s=='normal':
                paths[key] = nav
            for suffix,items in (('daily',[{k:v for k,v in row.items() if k=='day' or k.startswith('A_')}
                                            for row in rows]),('orders',orders),('signals',trace)):
                f = path/(s+'_'+key+'_'+suffix+'.csv')
                r.write_csv(f,items)
                files[f.name] = sha(f)
        spans = effects(traces['B'],traces['F'],days,data[2])
        if s=='normal':
            spells = spans
        require(spans==spells, 'stress changed market signal')
        cases[s] = results
        deltas[s] = {b+'-'+c:delta(results[b],results[c]) for b,c in PAIRS}
        print(s,'reconciled',flush=True)
    ci = blocks.intervals(paths,YEARS,PAIRS,seed=20261217)
    ncycles = len({k['cycle_start'] for k in spells})
    result = dict(protocol=REG,archive=PRIOR,inputs=digest,script=sha(Path(__file__)),
                  statistics=sha(Path(blocks.__file__)),cases=cases,deltas=deltas,ci=ci,
                  spells=spells,cycles=ncycles,continuation=continuation(prior,days),
                  verdicts={q:verdict(q,deltas,ci,ncycles) for q in deltas['normal']},files=files)
    with (path/'summary.json').open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)


if __name__=='__main__':
    run()
