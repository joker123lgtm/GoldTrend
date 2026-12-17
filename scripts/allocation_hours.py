"""V7.0 A02, 20261215. Validate 2026 hourly coverage before delay diagnostics."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

import allocation_replay as ar
from allocation_report import attribution, read
from audit_store import parse_quotes
import collect_allocation_hours as src
import premium_study as p
import replay_attribution as r
from replay_attribution import require, check

INPUT = src.ROOT/'input'/'20261215T221550531389'
BASE = ar.OUT/'20261215T141116198087Z'
A01_HASH = '84bc87852e29ac9c487ec9b60942e106d13f52e0c986e3e7c745b72bc34c5eb5'
HOUR_HASH = '65b293d705fe25ad2238c986fe11f9cc4f1f2eea6282b0c2f0c00886b10e2e73'
START = '2026-01-01'
SLOTS = ['10:30:00','11:30:00','14:00:00','15:00:00']
RULES = ('B','D','K')
TOL = .000500001
SSE_CHANGE = '2026-07-06'


def close_regime(s,day):
    # Explanatory tags only. Do not change the pre-registered acceptance rule.
    if s.startswith('1'):
        return 'SZ'
    return 'SH_before' if day < SSE_CHANGE else 'SH_after'


def inputs():
    require(r.sha(INPUT/'manifest.json')==HOUR_HASH and r.sha(BASE/'manifest.json')==A01_HASH,
            'review A01 or hour snapshot')
    receipt = json.loads((INPUT/'manifest.json').read_bytes())
    frozen = json.loads((BASE/'manifest.json').read_bytes())
    require(receipt['protocol']==r.sha(src.PROTOCOL)==src.PIN and
            receipt['collector']==r.sha(Path(src.__file__)) and
            frozen['engine']==r.sha(Path(ar.__file__)) and frozen['protocol']==r.sha(ar.PROTOCOL),
            'review A02 versions')
    data,_,_,halts,_,digest = p.evidence()
    require(frozen['inputs']==digest and sorted(halts)==frozen['halts'],'changed daily inputs')
    days = [d for d in data[0]['518880'] if START<=d<=r.END]
    daily = defaultdict(dict)
    with closing(sqlite3.connect((r.STORE/'goldtrend.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        for s,d,source,*bar in db.execute("""SELECT symbol,t,provider,o,h,l,c,shares
            FROM quotes WHERE provider IN ('sina','tencent') AND received<=? AND t BETWEEN ? AND ?
            ORDER BY symbol,t,provider""",(r.VINTAGE,START,r.END)):
            if s in src.SYMBOLS:
                require(source not in daily[s,d],'multiple daily versions')
                daily[s,d][source] = bar
                if source=='tencent':
                    require((bar[0],bar[3],bar[4])==data[0][s][d],'open, close or unit mismatch')
        for s,kind in db.execute("""SELECT symbol,kind FROM events WHERE day BETWEEN ? AND ?
                                   AND kind='split'""",(START,r.END)):
            require(s not in src.SYMBOLS,'review unit event')
    hours = defaultdict(list)
    for s in src.SYMBOLS:
        rec = receipt['quotes'][s]
        raw = INPUT/(s+'.raw')
        require(rec['sha256']==r.sha(raw) and rec['url']==src.url(s)
                and rec['received'][:10]>r.END,'review receipt')
        prev = ''
        for stamp,row in parse_quotes('minutes_'+s,raw.read_bytes(),r.END):
            require(stamp>prev,'hour sequence')
            prev = stamp
            if stamp[:10] >= START:
                require(stamp[:10] in days,'unexpected session')
                hours[s,stamp[:10]].append((stamp[11:],row[3:] if row else None))
    return data, frozen, days, daily, hours, halts


def assess(s,day,pair,hours,halts):
    issues = []
    if s=='513100' and day in halts:
        issues.append('halt_notice')
    if {x for x in pair} != {'tencent','sina'}:
        issues.append('single_or_missing')
    elif (any(abs(x-y)>TOL for x,y in zip(pair['sina'][:4],pair['tencent'][:4]))
          or min(pair['sina'][4],pair['tencent'][4])<=0):
        issues.append('daily_conflict')
    slots = [t for t,_ in hours]
    if slots!=SLOTS:
        issues.append('incomplete_hours')
    if not slots or slots[0]!=SLOTS[0]:
        issues.append('no_1030')
    valid = [bar for _,bar in hours if bar and bar[4]>0]
    if len(valid)!=len(hours) or not valid:
        issues.append('invalid_or_zero')
    gap = None
    if valid and len(valid)==len(hours) and 'sina' in pair:
        aggregated = [valid[0][0],max(x[1] for x in valid),min(x[2] for x in valid),valid[-1][3]]
        for field,v,w in zip(('open','high','low','close'),aggregated,pair['sina']):
            if abs(v-w)>TOL:
                issues.append(field+'_conflict')
        gap = sum(x[4] for x in valid)-pair['sina'][4]
        if gap>0:
            issues.append('excess_volume')
    return dict(symbol=s,day=day,regime=close_regime(s,day),
                first_slot=slots[0] if slots else '',bars=len(hours),
                first_open=valid[0][0] if valid else None,first_shares=valid[0][4] if valid else None,
                volume_gap=gap,issues='|'.join(issues),usable=not issues,
                delayed=None if issues else valid[0][3])


def orders_for(key,frozen):
    path = BASE/key
    for file,digest in frozen['paths'][key]['files'].items():
        require(r.sha(path/file)==digest,'A01 changed '+file)
    return read(path/'orders.csv'),read(path/'daily.csv')


def coverage(frozen,checks):
    audit,summary = [],{}
    for rule in RULES:
        orders,_ = orders_for('normal_'+rule,frozen)
        fills = [t for t in orders if t['day']>=START and int(t['filled'])]
        seen = []
        for t in fills:
            obs = checks[t['symbol'],t['day']]
            seen.append(obs)
            audit.append(dict(rule=rule,qty=int(t['filled']),open_proxy=float(t['open_proxy']),**obs))
        count = sum(x['usable'] for x in seen)
        require(fills,'no 2026 orders')
        summary[rule] = dict(orders=len(fills),usable=count,fraction=count/len(fills),
                             halt_notional=sum(abs(int(t['filled']))*float(t['open_proxy'])
                                               for t,x in zip(fills,seen) if 'halt_notice' in x['issues']),
                             halt=sum('halt_notice' in x['issues'] for x in seen),
                             close_conflict=sum('close_conflict' in x['issues'] for x in seen))
    return audit,summary


def contributions(frozen):
    # Unchanged A01 paths only. Link 2026 standalone returns, without annualizing.
    result = {}
    for rule in RULES:
        orders,daily = orders_for('normal_'+rule,frozen)
        start = float([x for x in daily if x['day']<START][-1]['A_nav'])
        scale = r.CAPITAL/start
        selected = [{k:float(v)*scale if k in ('A_nav','A_fee') or k.startswith('A_pnl_') else v
                     for k,v in x.items()} for x in daily if x['day']>=START]
        fees = [dict(x,cost=float(x['cost'])*scale) for x in orders if x['day']>=START]
        result[rule] = attribution(selected,fees,1.)
        check(sum(result[rule].values()),frozen['paths']['normal_'+rule]['metrics']['return_2026'],
              '2026 linked return')
    return result


def run():
    _,frozen,days,daily,hours,halts = inputs()
    checks = {(s,d):assess(s,d,daily[s,d],hours[s,d],halts) for s in src.SYMBOLS for d in days}
    audit,summary = coverage(frozen,checks)
    records = list(checks.values())
    problems = Counter(t for x in records if x['issues'] for t in x['issues'].split('|'))
    sufficient = all(v['fraction']>=.8 for v in summary.values())
    # Coverage is assessed before using any delayed price for a strategy decision.
    stats = dict(a01=A01_HASH,input=HOUR_HASH,protocol=src.PIN,script=r.sha(Path(__file__)),
                 report=r.sha(Path(attribution.__code__.co_filename)),parser=r.sha(Path(parse_quotes.__code__.co_filename)),
                 symbols=len(src.SYMBOLS),days=len(days),security_days=len(checks),bars=sum(x['bars'] for x in records),
                 delayed_replay_eligible=sufficient,coverage=summary,issues=problems,
                 usable=sum(x['usable'] for x in records),attribution_2026_original=contributions(frozen),
                 regimes={k:dict(days=sum(x['regime']==k for x in records),
                                 close_conflict=sum('close_conflict' in x['issues']
                                                    for x in records if x['regime']==k))
                          for k in ('SH_before','SH_after','SZ')},
                 exact_volume=sum(x['volume_gap']==0 for x in records),
                 volume_below_daily=sum((x['volume_gap'] or 0)<0 for x in records),
                 no_1030_vs_notices=sorted(halts.symmetric_difference(
                     x['day'] for x in records if x['symbol']=='513100' and 'no_1030' in x['issues'])))
    path = src.ROOT/'runs'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    path.mkdir(parents=True,exist_ok=False)
    r.write_csv(path/'coverage.csv',records)
    r.write_csv(path/'orders.csv',audit)
    with (path/'summary.json').open('x',encoding='utf8') as f:
        json.dump(stats,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(path)
    print(json.dumps(stats,ensure_ascii=False))


if __name__=='__main__':
    run()
