"""V7.0 R05. Cross the frozen gold and Nasdaq volatility inputs, offline only."""
from datetime import datetime, timezone
import json
from pathlib import Path

import risk_forecast_20261218 as risk
import risk_check_20261218 as frozen
import risk_study_20261218 as study
from replay_attribution import ROOT, STORE, check, require, sha

PLAN = ROOT/'docs/v70/GoldTrend_V7.0_周更波动率双输入拆分登记_20261218.md'
PIN = '40d9431d1d92d186dad3120478ec846fb0e9ad90db2efb5716e45725c1c76313'
R04 = STORE/'risk/reopen/20261218T154234562453Z/summary.json'
REFERENCE = '559d17e59f49767a8524538b859cb11cb8d8c1f177e4e282e1acfd5db10e9a77'
MODES = dict(normal='open_2',expensive='open_10',halt='reject_2',both='reject_10')


def effect(B,G,N,W):
    g,n = (G-B,W-N),(N-B,W-G)
    gold,nas = sum(g)/2,sum(n)/2
    check(gold+nas,W-B,'input decomposition')
    return dict(gold=gold,nas=nas,gold_margins=g,nas_margins=n,interaction=W-G-N+B,
                joint=W-B)


def combine(rule, old, new):
    require(rule in ('G','N'),'unknown intervention')
    return [new[0],old[1]] if rule=='G' else [old[0],new[1]]


def mixed(rule, signal, hist, reference):
    if rule in ('B','W'):
        return risk.forecast(rule,signal,hist)
    b = risk.forecast('B',signal,hist)
    w = risk.forecast('W',signal,hist)
    require(b['vol_date']==w['vol_date'],'forecast clock')
    sigma = combine(rule,b['sigma'],w['sigma'])
    momentum = hist[-1][2][1]>hist[-253][2][1]
    return dict(b,sigma=sigma,target=risk.targets(b,sigma,momentum))


def differences(candidate,base):
    out = {}
    for name,cols in [('signals',('gold','nas')), ('daily',('A_q_518880','A_q_513100'))]:
        left,right = candidate[name],base[name]
        require(len(left)==len(right)==1212 and
                all(x['day']==y['day'] for x,y in zip(left,right)),'time alignment')
        for col in cols:
            out[col] = sum(x[col]!=y[col] for x,y in zip(left,right))
    return out


def run():
    require(sha(PLAN)==PIN and sha(R04)==REFERENCE and sha(frozen.R01)==frozen.R_PIN,'version')
    history = json.loads(frozen.R01.read_bytes())
    previous = json.loads(R04.read_bytes())
    for name,digest in history['scripts'].items():
        require(sha(ROOT/'scripts'/name)==digest,'R01 implementation')
    gold,data,halts,_,digest = study.inputs()
    require(digest==history['inputs'] and len(halts)==101,'market inputs')
    gold.rule_signal = mixed
    cases,hashes,changes,margins = {},{},{},{}
    for mode,ref in MODES.items():
        metrics = cases[mode] = {}
        for rule in 'BGNW':
            m,nav,tables = gold.simulate(data,halts,mode,'518880',rule,None)
            metrics[rule] = {k:m[k] for k in ('cagr','mdd','vol','trades','max_underwater','cost','ending')}
            signature = {k:study.batch.csv_digest(rows) for k,rows in tables.items()}
            hashes[mode+'_'+rule] = signature
            if rule in 'BW':
                require(signature==previous['tables'][ref+'_'+rule], 'reference replay')
                require(all(previous['results'][ref][rule]['metrics'][k]==v
                            for k,v in metrics[rule].items()), 'reference statistics')
            if rule=='B':
                base,anchor = tables,m
            else:
                metrics[rule]['segment_delta'] = {d:v['ret']-anchor['segments'][d]['ret']
                                                 for d,v in m['segments'].items()}
                if mode=='normal':
                    changes[rule] = differences(tables,base)
        margins[mode] = effect(**{k:v['cagr'] for k,v in metrics.items()})
    return dict(version='V7.0 R05 20261218',protocol=PIN,r04=REFERENCE,script=sha(Path(__file__)),
                inputs=digest,hashes=hashes,cases=cases,changes=changes,margins=margins)


if __name__=='__main__':
    result = run()
    folder = STORE/'risk'/'channels'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    file = folder/'summary.json'
    with file.open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)
    print(file,sha(file))
