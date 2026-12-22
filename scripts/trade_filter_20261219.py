"""T01. Test a fixed small-add rule on immutable B and W research paths."""
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import risk_check_20261218 as frozen
import risk_study_20261218 as study
import risk_channels_20261218 as channels
from replay_attribution import ROOT, STORE, SYMBOLS, check, require, sha, write_csv

PLAN = ROOT/'docs/v70/GoldTrend_V7.0_主仓小额加仓检验登记_20261219.md'
PIN = 'e8d91232d4394989399a25d53518dca13bbf6ca77d44a797d9a3f0262c76cf19'
LIMIT = 5000
MODES = {'normal':'open_2', 'expensive':'open_10', 'halt':'reject_2', 'both':'reject_10'}
PAIRS = tuple((b+x,b+y) for b in 'BW' for x,y in ('CU','FU','CF'))


def small_add(state, plan, j, price):
    qty = plan['A'][j]
    return (state['A']['q'][j] == state['shadow'][j]['q'] > 0 and
            qty == plan['shadow'][j] > 0 and qty*price < LIMIT-1e-8)


def install(model, policy, log):
    """Wrap only a fresh offline module. Keep a single original signal per day."""
    require(policy in ('U','C','F'),'invalid policy')
    original = model.planned
    previous = set()

    def planned(hist,state,changes,turn,ex=None):
        raw = original(hist,state,changes,turn,ex)
        prices = [hist[-1][2][j]-raw['ex'].get(s,{}).get('amount',0.)
                  for j,s in enumerate(SYMBOLS[:2])]
        eligible = {j for j,p in enumerate(prices) if small_add(state,raw,j,p)}
        skipped = (eligible-previous if policy=='C' else eligible if policy=='F' else set())
        for j in sorted(eligible):
            log.append(dict(signal_day=raw['source'],symbol=SYMBOLS[j],qty=raw['A'][j],
                            reference=prices[j],amount=raw['A'][j]*prices[j],
                            previous=j in previous,skipped=j in skipped))
        previous.clear()
        previous.update(eligible)
        if not skipped:
            return raw

        # Recompute reservations and all dependent orders. Mask only the affected
        # shadow targets for sizing; retain the unmodified signal for audit.
        signal = raw['signal']
        sizing = list(signal['target'])
        for j in skipped:
            f = state['shadow'][j]
            value = f['q']*prices[j]
            sizing[j] = value/(value+f['cash'])
        targets = model.targets
        try:
            model.targets = lambda *_: dict(signal,target=sizing)
            adjusted = original(hist,state,changes,turn,ex)
        finally:
            model.targets = targets
        adjusted['signal'] = signal
        for j in range(2):
            for leg in ('A','shadow'):
                before,after = raw[leg][j],adjusted[leg][j]
                if j in skipped:
                    require(before>0 and after==0,'unmasked add')
                elif before<=0:
                    require(after==before,'changed main sale')
        return adjusted

    model.planned = planned


def replay(gold, data, halts, mode, name):
    base = study.batch.base
    log = []
    def factory():
        api = base.replay_module()
        original = api.engine
        def engine(stress):
            model = original(stress)
            install(model,name[1],log)
            return model
        api.engine = engine
        return api
    gold.g = SimpleNamespace(**{**vars(base),'replay_module':factory})
    m,nav,tables,tape = study.replay(gold,data,halts,'518880',name[0],mode)
    require(len(tape)==1212 and len(nav)==1213,'calendar')
    orders = {(o['symbol'],o['signal_day']):o for o in tables['orders']}
    for e in log:
        order = orders.get((e['symbol'],e['signal_day']))
        if e['skipped']:
            require(order is None,'unexpected order')
        else:
            require(order and order['requested']==e['qty'],'unexpected size')
        e.update(day=order['day'] if order else '',filled=order['filled'] if order else 0)
    return m,nav,tables,log


def assess(delta, name):
    b = name[0]
    key = name+'-'+b+'U'
    v = delta['normal'][key]
    tests = dict(net=v['cagr']>=.0005, cost=v['cost']<0, depth=v['mdd']>=-.005,
                 vol=v['vol']<=.005, recovery=v['max_underwater']<=30,
                 breadth=sum(y>=0 for y in v['ret'].values())>=3,
                 leave_out=min(v['without'].values())>0,
                 stress=all(delta[m][key]['cagr']>=0 for m in MODES if m!='normal'))
    if name[1]=='C':
        tests['simpler'] = delta['normal'][name+'-'+b+'F']['cagr']>0
    return dict(tests=tests,economic=all(tests.values()))


def run():
    require(sha(PLAN)==PIN and sha(frozen.R01)==frozen.R_PIN and
            sha(channels.R04)==channels.REFERENCE,'input pins')
    prior = json.loads(frozen.R01.read_bytes())
    reference = json.loads(channels.R04.read_bytes())
    for script,digest in prior['scripts'].items():
        require(sha(ROOT/'scripts'/script)==digest,'replay changed')
    gold,data,halts,_,digest = study.inputs()
    require(len(halts)==101 and digest==prior['inputs'],'market vintage')
    metrics,delta,paths,files,signatures,activity = {},{},{},{},{},{}
    for mode,ref in MODES.items():
        cases = metrics[mode] = {}
        activity[mode] = {}
        for b in 'BW':
            for policy in 'UCF':
                name = b+policy
                m,nav,tables,log = replay(gold,data,halts,mode,name)
                label = mode+'_'+name
                hashes = {k:study.batch.csv_digest(v) for k,v in tables.items()}
                signatures[label] = hashes
                if policy=='U':
                    require(hashes==reference['tables'][ref+'_'+b],'path changed')
                    require(all(reference['results'][ref][b]['metrics'][k]==v
                                for k,v in m.items()),'metrics changed')
                else:
                    require(hashes['signals']==signatures[mode+'_'+b+'U']['signals'],
                            'changed base signal')
                activity[mode][name] = dict(eligible=len(log),
                        blocked=sum(e['skipped'] for e in log),filled=sum(e['filled']>0 for e in log))
                cases[name] = m
                if mode=='normal':
                    paths[name] = nav
                for kind in ('daily','orders'):
                    files[label+'_'+kind] = tables[kind]
                if log:
                    files[label+'_events'] = log
        delta[mode] = {a+'-'+b:study.batch.base.delta(cases[a],cases[b]) for a,b in PAIRS}
        for pair,d in delta[mode].items():
            a,b = pair.split('-')
            d['gross_gap'] = d['ending']+d['cost']
            check(d['gross_gap'],sum(cases[a]['net_by_asset'].values())+cases[a]['cost']
                   -sum(cases[b]['net_by_asset'].values())-cases[b]['cost'],'fee bridge')
        print(mode,'reconciled',flush=True)
    ci = gold.blocks.intervals(paths,gold.g.YEARS,PAIRS,reps=5000,seed=20261219)
    verdicts = {b+k:assess(delta,b+k) for b in 'BW' for k in 'CF'}
    result = dict(version='V7.0 T01 20261219',protocol=PIN,r01=frozen.R_PIN,
                  r04=channels.REFERENCE,inputs=digest,script=sha(Path(__file__)),
                  metrics=metrics,delta=delta,activity=activity,hashes=signatures,
                  ci=ci,verdicts=verdicts,files={k:study.batch.csv_digest(v) for k,v in files.items()})
    return result,files


if __name__=='__main__':
    result,files = run()
    folder = STORE/'trade_filter'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    for key,rows in files.items():
        file = folder/(key+'.csv')
        write_csv(file,rows)
        require(sha(file)==result['files'][key],'output hash')
    with (folder/'summary.json').open('x',encoding='utf8') as out:
        json.dump(result,out,indent=2,allow_nan=False)
    print(folder,sha(folder/'summary.json'))
