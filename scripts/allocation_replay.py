"""GoldTrend V7.0 A01, 20261215. Isolated replay of funding and risk targets."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from math import fsum, sqrt
from pathlib import Path
from statistics import correlation, stdev

import premium_study as p
import replay_attribution as r
from replay_attribution import require, check

PROTOCOL = r.ROOT/'docs/v70/GoldTrend_V7.0_主仓配置检验登记_20261215.md'
PIN = 'ca1668e22aa388ea5376ce0e3be60930d7d614473fbe0ff7c5ebb8a6e76dd687'
RULES = ('B', 'D', 'S', 'E', 'H', 'K')
FIXED = .12/sqrt(2)
OUT = r.STORE/'allocation'


def balance(shadow, prices):
    """Equalize signal capital using signal cash only. Positive is toward gold."""
    g, n = shadow
    before = g['cash'] + n['cash']
    ideal = (before + n['q']*prices[1] - g['q']*prices[0])/2
    new = min(before, max(0., ideal))
    change = new - g['cash']
    g['cash'], n['cash'] = new, before-new
    check(g['cash'] + n['cash'], before, 'signal cash transfer')
    return change


def dependence(hist, sig):
    # Exactly the same previous-week endpoint as both frozen volatilities.
    end = next(i for i in range(len(hist)-1,-1,-1) if hist[i][0] == sig['vol_date'])
    require(60 <= end < len(hist)-1, 'unexpected volatility timestamp')
    returns = []
    for j in (0, 1):
        px = [row[2][j] for row in hist[end-60:end+1]]
        ret = [b/a-1 for a,b in zip(px,px[1:])]
        check(stdev(ret)*sqrt(252), sig['sigma'][j], 'volatility window')
        returns.append(ret)
    rho = correlation(*returns)
    require(-1 < rho <= 1, 'degenerate covariance')
    return rho


def risk(weights, sigma, rho):
    g, n = (a*b for a,b in zip(weights,sigma))
    return sqrt(g*g + n*n + 2*rho*g*n)


def allocation(rule, cap, sigma, rho, raw, reference=None):
    """Return per-sleeve targets, desired portfolio risk and common cap multiplier."""
    require(rule in RULES and min(*cap,*sigma)>0, 'invalid rule, capital or vol')
    if rule in ('B','D','S'):
        t = (.5,.5) if rule == 'S' else tuple(raw)
        return t, risk([a*b for a,b in zip(cap,t)],sigma,rho), 1.
    if rule in ('E','H'):
        require(reference is not None, 'missing signal-date reference')
    budget = reference['target_risk'] if rule == 'E' else FIXED
    direction = ((reference['wg'],reference['wn']) if rule == 'H'
                 else (1/sigma[0],1/sigma[1]))
    vol = risk(direction,sigma,rho)
    require(min(vol,budget)>0, 'zero main risk')
    ratios = [budget*w/(vol*c) for w,c in zip(direction,cap)]
    scale = 1/max(1.,*ratios)
    t = tuple(min(1.,x*scale) for x in ratios)
    realized = risk([a*b for a,b in zip(cap,t)],sigma,rho)
    check(realized,budget*scale,'budget scaling')
    return t, budget, scale


def instrument(model, rule, reference):
    """Wrap an isolated namespace only. No reference can be read after the signal date."""
    original, targets = model.planned, model.targets
    traces, cache = {}, {}

    def planned(hist, state, changes, turn, ex=None):
        day, _, close, _ = hist[-1]
        require(day not in traces, 'duplicate plan')
        prices = [close[j]-(ex or {}).get(s,{}).get('amount',0.) for j,s in enumerate(model.S[:2])]
        shadow, nav = state['shadow'],state['A']['nav']
        transfer = balance(shadow,prices) if turn and rule in ('D','S') else 0.
        cap = [(f['cash']+f['q']*pv)/nav for f,pv in zip(shadow,prices)]
        sig = targets(hist,changes,turn)
        if sig['vol_date'] not in cache:
            cache[sig['vol_date']] = dependence(hist, sig)
        rho = cache[sig['vol_date']]
        ref = reference[day] if rule in ('E','H') else None
        if ref is not None:
            require((ref['signal'],ref['vol_date'])==(day,sig['vol_date']), 'unaligned reference')
        t, budget, scale = allocation(rule,cap,sig['sigma'],rho,sig['target'],ref)
        w = [a*b for a,b in zip(cap,t)]
        traces[day] = dict(signal=day,vol_date=sig['vol_date'],rho=rho,
                           vg=sig['sigma'][0],vn=sig['sigma'][1],cap_g=cap[0],cap_n=cap[1],
                           gold_share=cap[0]/sum(cap),transfer=transfer,
                           tg=t[0],tn=t[1],wg=w[0],wn=w[1],budget=budget,scale=scale,
                           target_risk=risk(w,sig['sigma'],rho))
        patched = dict(sig,target=list(t))
        model.targets = lambda h,c,m: patched
        try:
            return original(hist,state,changes,turn,ex)
        finally:
            model.targets = targets

    model.planned = planned
    return traces


def simulate(rule, scenario, data, halts, reference):
    require(scenario in p.SCENARIOS, 'unexpected scenario')
    model = r.engine(stress=scenario in ('expensive','both'))
    trace = instrument(model,rule,reference)
    blocked = {('513100',d) for d in halts} if scenario in ('halt','both') else set()
    daily, orders = r.replay(model,*data,blocked=blocked)
    orders = [t for t in orders if t['account']=='A']
    days = [x['day'] for x in daily]
    require(len(days)==2170 and list(trace)==[r.ANCHOR,*days[:-1]], 'plan alignment')
    if rule=='B' and scenario in ('normal','expensive'):
        p.match_previous(daily,orders,scenario)
    return daily, orders, trace


def run():
    require(r.sha(PROTOCOL)==PIN, 'A01 registration changed')
    data, _, _, halts, _, digest = p.evidence()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out = OUT/stamp
    out.mkdir(parents=True,exist_ok=False)
    print(out,flush=True)
    manifest = dict(protocol=PIN,inputs=digest,model=r.FROZEN,engine=r.sha(Path(__file__)),
                    replay=r.sha(Path(r.__file__)),source=r.sha(Path(p.__file__)),
                    halts=sorted(halts),paths={})
    for scenario in p.SCENARIOS:
        ref = None
        for rule in RULES:
            rows, fills, trace = simulate(rule,scenario,data,halts,ref)
            if rule=='B':
                ref = trace
            key = scenario+'_'+rule
            path = out/key
            path.mkdir()
            r.write_csv(path/'daily.csv',[{k:v for k,v in a.items() if k=='day' or k.startswith('A_')}
                                          for a in rows])
            r.write_csv(path/'orders.csv',fills)
            r.write_csv(path/'signals.csv',list(trace.values()))
            m = r.metrics(rows,fills,'A')
            manifest['paths'][key] = dict(metrics=m,files={f.name:r.sha(f) for f in path.glob('*.csv')})
            print(key,'reconciled',flush=True)
    with (out/'manifest.json').open('x',encoding='utf8') as f:
        json.dump(manifest,f,ensure_ascii=False,indent=2,allow_nan=False)


if __name__=='__main__':
    run()
