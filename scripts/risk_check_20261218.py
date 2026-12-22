"""R02. Read-only verification of R01 plus a frozen common market-quality shock."""
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import risk_study_20261218 as study
from replay_attribution import ROOT, STORE, sha, check, require, write_csv

REGISTER = ROOT/'docs/v70/GoldTrend_V7.0_波动率成交排错补充登记_20261218.md'
REG = '3c94e6ba71fb365fa4cd62ee190c9b9d3ac1062bed6c0f0fe6a7b3785387720f'
R01 = ROOT/'local_audit/risk/20261218T122734308229Z/summary.json'
R_PIN = '6addc2adb1dfda128932fd089e884bcf7b2a88bbbcd94edb04180bd785fe0b58'
Q02 = STORE/'quality/runs/20261217T064825184441Z/summary.json'
Q_PIN = 'bff14f1839cb086076dec2226cb85910940fe5be16f943d3dbab42d6383c043c'


def quality(daily, bars):
    blocked = {}
    for key, x in daily.items():
        if x['tradable']=='True' and x['strict']!='True':
            blocked[key] = 'daily_review'
    for key, x in bars.items():
        require(key in daily, 'missing day')
        if x['open_5m'] in ('late','conflict','early'):
            blocked[key] = blocked.get(key,'') + '/' + x['open_5m']
    return blocked


def indexed(rows):
    out = {(x['symbol'],x['day']):x for x in rows}
    require(len(out)==len(rows), 'duplicate quote key')
    return out


def lock_rows(folder, summary, name):
    path = folder/name
    require(sha(path)==summary['files'][name], 'input changed '+name)
    with path.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def inspect(normal, daily, bars, deny):
    output = {}
    for rule in study.risk.RULES:
        orders = normal[rule+'_orders.csv']
        counts, issues = Counter(), []
        for o in orders:
            if not int(o['filled']):
                continue
            key = o['symbol'],o['day']
            row = daily[key]
            check(float(o['open_proxy'])*1000,int(row['tx_open']),'daily reference')
            counts['filled'] += 1
            counts['strict'] += int(row['strict']=='True')
            if o['day']>='2026-01-01':
                counts['year'] += 1
                counts[bars[key]['open_5m']] += 1
            if key in deny:
                issues.append(dict(symbol=key[0],day=key[1],qty=int(o['filled']),
                                   status=deny[key],flags=row['flags']))
        output[rule] = dict(counts=dict(counts),issues=issues)
    return output


def install(module, denied):
    """Wrap only the execution mask in this private G02 namespace."""
    original = module.g
    def factory():
        api = original.replay_module()
        run = api.replay
        def replay(*args, blocked, **kwargs):
            return run(*args,blocked=set(blocked).union(denied),**kwargs)
        api.replay = replay
        return api
    module.g = SimpleNamespace(**{**vars(original),'replay_module':factory})


def run():
    require(sha(REGISTER)==REG and sha(R01)==R_PIN and sha(Q02)==Q_PIN, 'pinned input changed')
    original = json.loads(R01.read_bytes())
    quality_summary = json.loads(Q02.read_bytes())
    verified, exports = study.run()
    require(json.loads(json.dumps(verified,allow_nan=False))==original,'R01 not reproduced')
    require(len(exports)==20 and all(sha(R01.parent/name)==study.batch.csv_digest(rows)
            for name,rows in exports.items()),'R01 exports differ')
    normal = {k+'_orders.csv':lock_rows(R01.parent,original,k+'_orders.csv')
              for k in study.risk.RULES}
    daily, bars = [indexed(lock_rows(Q02.parent,quality_summary,name))
                   for name in ('daily.csv','first_five.csv')]
    denied = quality(daily,bars)
    audit = inspect(normal,daily,bars,denied)
    gold,data,halts,_,digest = study.inputs()
    require(digest==original['inputs'],'unexpected price inputs')
    install(gold,denied)
    result = dict(registration=REG, script=sha(Path(__file__)), r01=R_PIN, q02=Q_PIN,
                  blocked=len(denied), causes=dict(Counter(denied.values())), audit=audit,
                  scenarios={}, tables={})
    for mode in gold.p.SCENARIOS:
        pair = result['scenarios'][mode] = {}
        for rule in 'BW':
            m,nav,t,_ = study.replay(gold,data,halts,'518880',rule,mode)
            impacted = [o for o in t['orders'] if (o['symbol'],o['day']) in denied]
            require(all(not x['filled'] for x in impacted),'forbidden fill')
            pair[rule] = dict(metrics=m, impacted=impacted)
            result['tables'][mode+'_'+rule] = {k:study.batch.csv_digest(v) for k,v in t.items()}
        gap = gold.g.delta(pair['W']['metrics'],pair['B']['metrics'])
        pair['gap'] = gap
        pair['retain'] = gap['cagr']>0 and gap['mdd']>=-.005 and gap['max_underwater']<=30
    result['retain_for_observation'] = all(p['retain'] for p in result['scenarios'].values())
    return result, [dict(symbol=s,day=d,reason=reason) for (s,d),reason in sorted(denied.items())]


if __name__ == '__main__':
    result, mask = run()
    folder = STORE/'risk'/'execution'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    write_csv(folder/'blocked.csv',mask)
    result['mask'] = sha(folder/'blocked.csv')
    with (folder/'summary.json').open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)
    print(folder,sha(folder/'summary.json'))
