"""V7.0 R04: attribution, concentration and paired reopening stress. Offline only."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from math import expm1, fsum, log1p
from pathlib import Path
from types import SimpleNamespace

import allocation_hours as hours
from collect_premium import verify
import premium_study
import risk_attribution_20261218 as attrib
import risk_check_20261218 as frozen
import risk_study_20261218 as study
from replay_attribution import ROOT, STORE, sha, require, check, write_csv

PLAN = ROOT/'docs/v70/GoldTrend_V7.0_周更波动率收益来源与复牌压力登记_20261218.md'
PIN = 'a5b4cbddcb0c6f4a7375fd4425c0c670d88e5f5a48405b61018acf31fd8ebf94'
NAS = '513100'
MODES = ('open','delayed','adverse','confirmed','reject')


def concentration(rows, years, base):
    """Neutralize relative returns inside chosen intervals, holding the horizon fixed."""
    gaps = [x['log_gap'] for x in rows]
    total = fsum(gaps)
    def shock(sub):
        removed = fsum(gaps[i] for i in sub)
        return dict(start=rows[sub[0]]['day'], end=rows[sub[-1]]['day'],
                    removed=removed, residual=(1+base)*expm1((total-removed)/years))
    windows = {}
    for length in (1,5,21,63,126):
        idx = max(range(len(gaps)-length+1), key=lambda i:fsum(gaps[i:i+length]))
        windows[str(length)] = shock(range(idx,idx+length))
    calendar = defaultdict(list)
    for i,row in enumerate(rows):
        calendar[row['day'][:7]].append(i)
    months = sorted(calendar,key=lambda m:fsum(gaps[i] for i in calendar[m]), reverse=True)
    cuts = {}
    for n in (1,3):
        sub = sorted(i for m in months[:n] for i in calendar[m])
        cuts[str(n)] = dict(months=months[:n], residual=shock(sub)['residual'])
    return dict(windows=windows, months=cuts, positive_months=sum(
        fsum(gaps[i] for i in indices)>0 for indices in calendar.values()), month_count=len(calendar))


def evidence(halts):
    require(sha(frozen.Q02)==frozen.Q_PIN, 'Q02 changed')
    q = json.loads(frozen.Q02.read_bytes())
    five = frozen.indexed(frozen.lock_rows(frozen.Q02.parent,q,'first_five.csv'))
    _,_,_,daily,source,locked = hours.inputs()
    require(halts == locked and len(halts)==101, 'halt calendar')
    notices = verify(premium_study.INPUT)['notice']
    extra = {x['PUBLISHDATEDesc'][:10]:x['ID'] for x in notices
             if x['TITLE']=='纳斯达克100交易型开放式指数证券投资基金临时停牌公告'
             and '2021-12-10'<x['PUBLISHDATEDesc'][:10]<='2026-12-11'}
    require(set(extra) <= halts, 'new second halt')
    rows = {}
    for day in sorted(halts):
        key = NAS, day
        t,bar = source[key][0]
        op,high,low,close,qty = bar
        tx = daily[key]['tencent']
        match = five[key]
        valid = (t=='11:30:00' and qty>0 and abs(op-tx[0])<.000500001
                 and tx[2]-.000500001<=low<=min(op,close)<=max(op,close)<=high<=tx[1]+.000500001)
        require(match['opening_session']=='reopen', 'time-slot convention')
        rows[day] = dict(day=day, first_end=t, open=op, high=high, low=low, close=close,
                         shares=qty, valid_hour=valid, secondary=extra.get(day,''),
                         slot=match['open_5m'], qty_gap=match['same_slot_qty_gap'])
    return rows


def adjust(execution, plan, evidence, mode, excluded):
    """Replace copies of open and volume in the settlement view, never price history."""
    day,op,close,vol = execution
    if day in excluded or mode=='reject':
        execution[3] = vol.copy()
        execution[3][1] = 0
        return
    if mode=='open':
        return
    require(mode in ('delayed','adverse','confirmed'), 'unexpected scenario')
    requested = {plan[k][1] for k in ('A','B','shadow')} - {0}
    if not requested:
        return
    signs = {x>0 for x in requested}
    require(len(signs)==1, 'opposing linked orders')
    if (not evidence['valid_hour'] or evidence['secondary'] or
        max(map(abs,requested))*100 > evidence['shares'] or
        (mode=='confirmed' and evidence['slot']!='match_multi')):
        execution[3] = vol.copy()
        execution[3][1] = 0
        return
    if mode in ('delayed','adverse'):
        field = 'close' if mode=='delayed' else ('high' if True in signs else 'low')
        execution[1] = op.copy()
        execution[1][1] = evidence[field]


def path(gold, data, quotes, rule, mode, bp, excluded=()):
    source = study.batch.base
    def factory():
        api = source.replay_module()
        original = api.engine
        def engine(stress):
            model = original(stress)
            require(stress==(bp!=2), 'commission assumption')
            model.SLIP = bp/10000
            settle = model.settle
            def execute(state,plan,bar):
                if bar[0] in quotes:
                    adjust(bar,plan,quotes[bar[0]],mode,excluded)
                return settle(state,plan,bar)
            model.settle = execute
            return model
        api.engine = engine
        return api
    gold.g = SimpleNamespace(**{**vars(source),'replay_module':factory})
    m, _, tables, tape = study.replay(gold, data, set(quotes), '518880', rule,
                                      'normal' if bp==2 else 'expensive')
    orders = [x for x in tables['orders'] if x['symbol']==NAS and x['day'] in quotes]
    require(not any(x['filled'] for x in orders if mode=='reject' or x['day'] in excluded),
            'blocked fill')
    return m, tables, orders


def run():
    require(sha(PLAN)==PIN and sha(frozen.R01)==frozen.R_PIN, 'study pins')
    original = json.loads(frozen.R01.read_bytes())
    for name,digest in original['scripts'].items():
        require(sha(ROOT/'scripts'/name)==digest,'R01 code changed')
    gold,data,halts,_,digest = study.inputs()
    require(digest==original['inputs'], 'input vintage')
    quotes = evidence(halts)
    baseline, verified, fills, tested, hashes = {},{},[],{},{}
    def paired(mode,bp,omit=''):
        label = f'{mode}_{bp}' + ('_'+omit if omit else '')
        cases = {}
        for rule in 'BW':
            m,tables,orders = path(gold,data,quotes,rule,mode,bp,{omit} if omit else set())
            cases[rule] = dict(metrics=m, requested=len(orders),
                               accepted=sum(x['filled']!=0 for x in orders))
            for x in orders:
                fills.append(dict(scenario=label,rule=rule,**x))
            hashes[label+'_'+rule] = {k:study.batch.csv_digest(rows) for k,rows in tables.items()}
            if bp in (2,10) and mode in ('open','reject') and not omit:
                ref = {('open',2):'normal', ('open',10):'expensive',
                       ('reject',2):'halt', ('reject',10):'both'}[mode,bp]
                stored = original['cases'][ref]['518880'+rule]
                require(all(stored[k]==v for k,v in m.items()), 'R01 metric drift')
                if rule=='B':
                    study.batch.validate_tables(tables,study.batch.G02,ref+'_518880B',
                                                json.loads((study.batch.G02/'summary.json').read_bytes()))
                else:
                    require(hashes[label+'_'+rule]==original['candidates'][ref+'_518880W'], 'W replay drift')
                verified[label+'_'+rule] = True
                if label=='open_2':
                    baseline[rule] = tables
        delta = study.batch.base.delta(cases['W']['metrics'],cases['B']['metrics'])
        cases.update(gap=delta, ok=delta['cagr']>0 and delta['mdd']>=-.005 and delta['max_underwater']<=30)
        tested[label] = cases

    for bp in (2,10):
        for mode in MODES:
            paired(mode,bp)
        print('reconciled',bp,flush=True)
    require(len(verified)==8, 'reference coverage')
    days = sorted({o['day'] for o in fills if o['scenario']=='open_2' and o['filled']})
    for d in days:
        paired('open',2,d)
    for bp in (20,40):
        for mode in ('open','reject'):
            paired(mode,bp)
    attribution, rows = attrib.decompose(data,baseline['B'],baseline['W'],study.batch.base.YEARS)
    base = tested['open_2']
    check(attribution['cagr_gap'],base['gap']['cagr'],'attribution')
    summary = concentration(rows,study.batch.base.YEARS,base['B']['metrics']['cagr'])
    state = dict(protocol=PIN, r01=frozen.R_PIN, q02=frozen.Q_PIN, hourly=hours.HOUR_HASH,
                 script=sha(Path(__file__)), attribution_code=sha(Path(attrib.__file__)),
                 checks=verified, tables=hashes, results=tested, dates=days,
                 observations=dict(Counter(x['slot'] for x in quotes.values())),
                 admissible=all(v['ok'] for k,v in tested.items() if k.split('_')[1] in ('2','10')),
                 attribution=attribution, concentration=summary)
    return state, dict(contributions=rows,market=list(quotes.values()),orders=fills)


if __name__ == '__main__':
    result, files = run()
    out = STORE/'risk'/'reopen'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    result['files'] = {}
    for name,rows in files.items():
        file = out/(name+'.csv')
        write_csv(file,rows)
        result['files'][name] = sha(file)
    with (out/'summary.json').open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)
    print(out,sha(out/'summary.json'))
