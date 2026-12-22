"""J01. Offline five-session joint-loss guards and common-state counterfactuals."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import stdev
from types import SimpleNamespace

import risk_check_20261218 as frozen
import risk_channels_20261218 as channels
import risk_forecast_20261218 as risk
import risk_study_20261218 as study
from replay_attribution import ROOT, STORE, SYMBOLS, SPLIT, require, sha, write_csv

PLAN = ROOT/'docs/v70/GoldTrend_V7.0_黄金纳指同跌保护登记_20261219.md'
PIN = '07821dcb33f9aaae8686dd7d3ced700d1d4311477905cfeadf196cd513f6a87b'
HORIZON = 5
PAIRS = tuple((b+x,b+y) for b in 'BW' for x,y in ('PU','RU','RP'))


def shock(hist):
    """One sigma for each instrument, estimated before the signal-day return."""
    require(len(hist)>=62,'insufficient history')
    if any(r[3][j]<=0 for r in hist[-2:] for j in (0,1)):
        return False
    for j in (0,1):
        prices = [r[2][j] for r in hist[-62:]]
        returns = [y/x-1 for x,y in zip(prices,prices[1:])]
        prior = stdev(returns[:-1])
        if prior<=0 or returns[-1] > -prior:
            return False
    return True


class Clock:
    def __init__(self):
        self.count = 0
        self.start = ''
        self.last = ''
        self.starts = []

    def step(self,hist):
        day = hist[-1][0]
        require(day>self.last,'repeated decision')
        self.last = day
        if self.count==0 and shock(hist):
            self.count = HORIZON
            self.start = day
            self.starts.append(day)
        if self.count==0:
            return '',0
        self.count -= 1
        return self.start,HORIZON-self.count


def limited(policy,base,hist,state,ex):
    """Only lower the signal weights. Actual sizing remains in the frozen engine."""
    require(policy in 'UPR' and len(policy)==1,'unknown guard')
    if policy=='U':
        return base
    cap = list(base['target'])
    if policy=='R':
        fresh = risk.forecast('E',base,hist)['target']
        cap = list(map(min,cap,fresh))
    for j,s in enumerate(SYMBOLS[:2]):
        f = state['shadow'][j]
        ref = hist[-1][2][j]-(ex or {}).get(s,{}).get('amount',0.)
        held = f['q']*ref
        require(ref>0 and held+f['cash']>0,'invalid balance')
        cap[j] = min(cap[j],held/(held+f['cash']))
    return dict(base,target=cap)


def fills(st):
    return [(t[0],t[2]) for t in st['A']['deals'] if t[2]]


def install(model,context,policy,clock,trace,isolated):
    """Only a temporary offline engine is wrapped. Forks never feed the primary state."""
    plan0,settle0 = model.planned,model.settle
    forks = {}
    engines = {p:study.r.engine(False) for p in 'UPR'} if isolated is not None else {}

    def planned(hist,state,changes,turn,ex=None):
        start,step = clock.step(hist)
        context.update(state=state,ex=ex,start=start,step=step)
        plan = plan0(hist,state,changes,turn,ex)
        if step:
            base = context['base']
            if policy!='U':
                require(max(plan['shadow'])<=0,'signal buy during guard')
            for p,child in engines.items():
                if step==1:
                    forks[p] = deepcopy(state)
                clone = forks[p]
                target = limited(p,base,hist,clone,ex)
                child.targets = lambda *_,t=target:t
                child.branch_plan = child.planned(hist,clone,changes,turn,ex)
                if p=='U':
                    require(child.branch_plan==plan,'fork plan mismatch')
                else:
                    require(max(child.branch_plan['shadow'])<=0,'fork signal buy')
        return plan

    def settle(st,plan,bar):
        out = settle0(st,plan,bar)
        if context['step']:
            event = dict(start=context['start'],step=context['step'],signal_day=plan['source'],
                         day=bar[0])
            row = dict(event)
            for j,s in enumerate(SYMBOLS[:2]):
                row[s+'_base'] = context['base']['target'][j]
                row[s+'_target'] = plan['signal']['target'][j]
                row[s+'_ordered'] = plan['A'][j]
                row[s+'_filled'] = dict(fills(st)).get(s,0)
            trace.append(row)
            for p,child in engines.items():
                clone = forks[p]
                child.settle(clone,child.branch_plan,bar)
                if p=='U':
                    require(clone==st,'fork state mismatch')
                event[p+'_nav'] = clone['A']['nav']
                event[p+'_fee'] = clone['A']['fee']
                event[p+'_fills'] = json.dumps(fills(clone),separators=(',',':'))
                if bar[0]==SPLIT:
                    study.r.convert_nasdaq(clone,[])
            if engines:
                isolated.append(event)
        return out

    model.planned,model.settle = planned,settle


def path(gold,data,halts,mode,name):
    source = study.batch.base
    b,policy = name
    context,clock,trace = {},Clock(),[]
    isolated = [] if mode=='normal' and policy=='U' else None

    def factory():
        api = source.replay_module()
        engine0 = api.engine
        def engine(stress):
            model = engine0(stress)
            install(model,context,policy,clock,trace,isolated)
            return model
        api.engine = engine
        return api

    def signal(rule,raw,hist,reference):
        require(rule==b,'wrong baseline')
        context['base'] = risk.forecast(b,raw,hist)
        if context['step']:
            return limited(policy,context['base'],hist,context['state'],context['ex'])
        return context['base']

    gold.g = SimpleNamespace(**{**vars(source),'replay_module':factory})
    gold.rule_signal = signal
    m,nav,tables = gold.simulate(data,halts,mode,'518880',b,None)
    require(len(nav)==1213 and len(trace)==len({t['day'] for t in trace}),'calendar')
    return m,nav,tables,clock.starts,trace,isolated


def verdict(delta,name):
    b = name[0]
    key = name+'-'+b+'U'
    v = delta['normal'][key]
    tests = dict(net=v['cagr']>=.0005,depth=v['mdd']>=0,recovery=v['max_underwater']<=0,
                 vol=v['vol']<=.005,breadth=sum(y>=0 for y in v['ret'].values())>=3,
                 leave_out=min(v['without'].values())>0,
                 stress=all(delta[k][key]['cagr']>=0 for k in channels.MODES if k!='normal'))
    if name[1]=='R':
        tests['simpler'] = delta['normal'][name+'-'+b+'P']['cagr']>0
    return dict(tests=tests,economic=all(tests.values()))


def run():
    require(sha(PLAN)==PIN and sha(frozen.R01)==frozen.R_PIN and
            sha(channels.R04)==channels.REFERENCE,'J01 pins')
    prior = json.loads(frozen.R01.read_bytes())
    reference = json.loads(channels.R04.read_bytes())
    for fn,digest in prior['scripts'].items():
        require(sha(ROOT/'scripts'/fn)==digest,'R01 changed')
    gold,data,halts,_,digest = study.inputs()
    require(digest==prior['inputs'] and len(halts)==101,'input vintage')
    days,metrics,paths,delta,hashes,files,actions = None,{},{},{},{},{},{}
    for mode,ref in channels.MODES.items():
        cases = metrics[mode] = {}
        for name in ('BU','BP','BR','WU','WP','WR'):
            m,nav,tables,starts,trace,forks = path(gold,data,halts,mode,name)
            if days is None:
                days = starts
            require(days==starts,'event calendar drift')
            label = mode+'_'+name
            h = hashes[label] = {k:study.batch.csv_digest(v) for k,v in tables.items()}
            if name[1]=='U':
                require(h==reference['tables'][ref+'_'+name[0]],'historical replay mismatch')
                require(all(reference['results'][ref][name[0]]['metrics'][k]==v
                            for k,v in m.items()),'historical metric mismatch')
            if mode=='normal':
                paths[name] = nav
                marks = {t['day']:t['A_nav'] for t in tables['daily']}
                m['stress_periods'] = [marks['2026-03-31']/marks['2026-01-29']-1,
                                       marks['2026-06-01']/marks['2026-03-31']-1]
            cases[name] = m
            actions[label] = dict(sessions=len(trace),
                target_days=sum(any(x[s+'_base']!=x[s+'_target'] for s in SYMBOLS[:2]) for x in trace),
                buys=[(x['day'],s,x[s+'_filled']) for x in trace for s in SYMBOLS[:2] if x[s+'_filled']>0])
            for kind in ('daily','orders'):
                files[label+'_'+kind] = tables[kind]
            if trace:
                files[label+'_trace'] = trace
            if forks:
                files[name+'_forks'] = forks
        delta[mode] = {a+'-'+b:study.batch.base.delta(cases[a],cases[b]) for a,b in PAIRS}
        print('reconciled',mode,flush=True)
    ci = gold.blocks.intervals(paths,gold.g.YEARS,PAIRS,reps=5000,seed=20261219)
    decision = {b+k:verdict(delta,b+k) for b in 'BW' for k in 'PR'}
    summary = dict(version='V7.0 J01 20261219',protocol=PIN,inputs=digest,script=sha(Path(__file__)),
                   r01=frozen.R_PIN,r04=channels.REFERENCE,starts=days,metrics=metrics,hashes=hashes,
                   delta=delta,actions=actions,ci=ci,verdicts=decision,
                   files={k:study.batch.csv_digest(rows) for k,rows in files.items()})
    return summary,files


if __name__=='__main__':
    result,files = run()
    out = STORE/'joint_loss'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    for name,rows in files.items():
        path_csv = out/(name+'.csv')
        write_csv(path_csv,rows)
        require(sha(path_csv)==result['files'][name],'digest mismatch')
    with (out/'summary.json').open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)
    print(out,sha(out/'summary.json'))
