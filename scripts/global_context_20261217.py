"""G01 V7.0 20261217. Post-trade context only. No macro variable is passed to the replay."""
from contextlib import closing
import csv
from datetime import datetime, timezone
from io import TextIOWrapper
import json
from math import isfinite, prod
from pathlib import Path
import re
import sqlite3
from zipfile import ZipFile

import global_replay_20261217 as study
import replay_attribution as r
from replay_attribution import require, sha, check

BASE = study.OUT.parent
PRIOR = study.OUT/'20261217T033607801040Z'
BIS = BASE/'inputs/20261217T032951554659Z'
FX = BASE/'inputs/20261217T033859816237Z'
REAL = BASE/'us_real/20261217T033339928527Z'
FRED = r.ROOT/'GoldTrend_V5.3/knowledge/20261208-cross-asset/reference/usdcny_fred_dexchus.csv'
PINS = {
    PRIOR/'summary.json':'a54116c25c3b75100b34da459f1c4117e1c27fd6353acd120d300a95b6c29e1f',
    BIS/'manifest.json':'8cde8391595ea3745315ea9272a6f2840c86b9bd16b435de64e6e260219f67a2',
    REAL/'manifest.json':'4e2cc02d8b2dac66a9aeb239bab9dfae85d6f1bc4ee6a07c4f0e0b625775ebc8',
    FX/'h10.html':'47f30b4d28bbe0d2511a45b173ff21dc928663a702d5ad5a64b18e996cf13df0',
    FRED:'dd5f91dd8868f78716becc8ebc3ac1c01faa56ebc15a340623feca842ecc9bf4',
}
SERIES = ('518880','513100','510300')
START,END = study.START,r.END


def rows(path):
    with path.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def point(series,day):
    d = max(t for t in series if t<=day)
    require(0<=r.elapsed(d,day)<=7,'stale context '+day)
    return d,series[d]


def policy():
    receipt = json.loads((BIS/'manifest.json').read_bytes())['policy']
    z = BIS/'policy.zip'
    require(sha(z)==receipt['sha256'],'policy checksum')
    values = {s:{} for s in ('US','CN','XM','JP')}
    meta = {}
    with ZipFile(z) as archive,archive.open('WS_CBPOL_csv_flat.csv') as f:
        for x in csv.reader(TextIOWrapper(f,encoding='utf-8-sig')):
            key = x[4].split(':')[0]
            if key not in values or not x[3].startswith('D:') or not '2021-12-01'<=x[5]<=END:
                continue
            require(x[7].startswith('368:') and x[8].startswith('0:'),'policy units')
            if x[6] in ('','NaN'):
                continue
            require(x[5] not in values[key] and isfinite(float(x[6])),'policy revision')
            values[key][x[5]] = float(x[6])
            meta[key] = x[10]
    require('18 Sep 2024' in meta['XM'] and 'Loan Prime Rate' in meta['CN'],'definition break')
    return values,meta


def dollar():
    body = (FX/'h10.html').read_text(encoding='utf8')
    receipt = json.loads((FX/'manifest.json').read_bytes())['h10']
    require('error' not in receipt and receipt['sha256']==PINS[FX/'h10.html'] and
            'Chinese yuan per U.S. dollar' in body,'FX units')
    quotes = {}
    for t,v in re.findall(r'>\s*(\d{1,2}-[A-Z]{3}-\d\d)\s*</th>\s*<td[^>]*>\s*([\d.]+)\s*</td>',body):
        d = datetime.strptime(t,'%d-%b-%y').date().isoformat()
        if '2021-12-01'<=d<=END:
            require(d not in quotes and 0<float(v)<100,'duplicate or invalid FX')
            quotes[d] = float(v)
    old = {x['observation_date']:float(x['DEXCHUS']) for x in rows(FRED)
           if x['observation_date']>=START and x['DEXCHUS'] not in ('','.')}
    common = set(old)&set(quotes)
    differences = sorted(t for t in common if abs(old[t]-quotes[t])>.00005)
    require(len(common)==len(old)>=1200 and max(quotes)==END and not differences,'check H10 vintage differences')
    return quotes,len(common)


def treasury():
    receipt = json.loads((REAL/'manifest.json').read_bytes())
    for v in receipt['receipts']:
        if 'file' in v:
            require(sha(REAL/v['file'])==v['sha256'],'treasury vintage')
    require(sha(REAL/'daily.csv')==receipt['sha256'],'real yield checksum')
    data = rows(REAL/'daily.csv')
    values = {x['day']:float(x['value']) for x in data}
    require(len(values)==len(data)==1257 and max(values)==END,'real yield horizon')
    return values


def domestic(days,us):
    bars,events,matched = {},{},{}
    with closing(sqlite3.connect((r.STORE/'goldtrend.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        for s in SERIES:
            by = {'tencent':{},'sina':{}}
            for t,source,o,h,l,c,vol in db.execute("""SELECT t,provider,o,h,l,c,shares FROM quotes
                WHERE symbol=? AND t BETWEEN ? AND ? AND provider IN ('tencent','sina') AND received<=?
                ORDER BY t""",(s,START,END,r.VINTAGE)):
                require(t not in by[source] and 0<l<=min(o,c)<=max(o,c)<=h and vol>0,'invalid '+s+t)
                by[source][t] = (o,h,l,c)
            require(set(by['tencent'])==set(days)-({r.SPLIT} if s=='513100' else set()),'price calendar')
            for d,q in by['sina'].items():
                require(max(abs(u-v) for u,v in zip(q,by['tencent'][d]))<=.000500001,'OHLC conflict')
            matched[s] = len(by['sina'])
            bars[s] = {d:q[3] for d,q in by['tencent'].items()}
        for s,d,kind,info in db.execute("""SELECT symbol,day,kind,detail FROM events
            WHERE day BETWEEN ? AND ? AND received<=? AND kind IN ('split','dividend','consolidation')""",
            (START,END,r.VINTAGE)):
            if s not in SERIES:
                continue
            obj = json.loads(info)
            key = s+'_'+d
            if kind=='split':
                event = (kind,float(obj['new_units_per_old']))
            elif kind=='dividend':
                event = (kind,round(float(obj['distribution_cny_per_unit']),6),obj['payable_date'])
            else:
                raise ValueError('unreviewed unit event')
            require(key not in events or event==events[key],'event revision')
            events[key] = event
        rates = r.inputs(db)[2]
    require(events.pop('513100_'+r.SPLIT)==('split',5.) and len(events)==5 and
            all(k.startswith('510300_') and v[0]=='dividend' for k,v in events.items()),'asset events')
    bars['513100'] = {d:c/(5 if d<r.SPLIT else 1) for d,c in bars['513100'].items()}
    # Compare Fed changes to BIS target mid-point changes. Same policy observation.
    keys = sorted(us)
    moves = {d:round(100*(us[d]-us[t])) for t,d in zip(keys,keys[1:]) if us[t]!=us[d] and d>START}
    require(moves=={d:v for d,v in rates.items() if START<d<=END},'rate conflict')
    return bars,events,matched,moves


def run():
    for file,pin in PINS.items():
        require(sha(file)==pin,'review '+file.name)
    report = json.loads((PRIOR/'summary.json').read_bytes())
    for file,pin in report['files'].items():
        require(sha(PRIOR/file)==pin,'replay drift '+file)
    daily = rows(PRIOR/'normal_B_daily.csv')
    days = [START]+[x['day'] for x in daily]
    rates,meta = policy()
    fx,overlap = dollar()
    bonds = treasury()
    bars,events,matched,moves = domestic(days,rates['US'])
    panel = dict(**rates,CNY=fx,TIPS=bonds)
    records = []
    for i,j in study.windows(days):
        start,end = days[i],days[j]
        rec = dict(start=start,end=end)
        for k,v in bars.items():
            rec['price_'+k] = v[end]/v[start]-1
        # Reinvested ex-day total return proxy for a research comparator only.
        idx = bars['510300']
        rec['broad_including_div'] = prod((idx[d]+events.get('510300_'+d,('',0))[1])/idx[prev]
                                         for prev,d in zip(days[i:j],days[i+1:j+1]))-1
        for k,series in panel.items():
            first,x = point(series,start)
            last,y = point(series,end)
            rec[k+'_from'],rec[k+'_to'] = first,last
            rec[k+'_open'],rec[k+'_end'] = x,y
        rec['CNY_change'] = rec['CNY_end']/rec['CNY_open']-1
        rec['XM_series_break'] = start<'2024-09-18'<=end
        for k,t in report['cases']['normal'].items():
            rec[k] = t['segments'][end]['ret']
        records.append(rec)
    out = BASE/'panels'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    r.write_csv(out/'periods.csv',records)
    # Source timestamps have not been aligned for decision-time use.
    r.write_csv(out/'background.csv',[dict(series=k,day=d,value=v[d])
                                      for k,v in panel.items() for d in sorted(v) if START<=d<=END])
    info = dict(pins={str(f.relative_to(r.ROOT)):v for f,v in PINS.items()},script=sha(Path(__file__)),
                definitions=meta,dual_source_days=matched,dividends=events,fed_moves=moves,fx_overlap=overlap,
                files={f.name:sha(f) for f in out.glob('*.csv')})
    with (out/'manifest.json').open('x',encoding='utf8') as f:
        json.dump(info,f,indent=2,allow_nan=False)
    print(out,matched,'H10 overlap',overlap,'Fed changes',len(moves))
    for rec in records:
        print(rec['end'],*[round(rec[k]*100,3) for k in (
            'price_518880','price_513100','price_510300','broad_including_div','CNY_change')],
            'levels',*[rec[k+'_end'] for k in panel])


if __name__=='__main__':
    run()
