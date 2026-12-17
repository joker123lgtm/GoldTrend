"""V7.0 Q01/Q02, 20261217. Immutable evidence and a panel in native integer ticks."""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
import json
from hashlib import sha256
import sqlite3

from collect_quality_20261217 import BASE,SH,SYMS,work
from replay_attribution import ROOT,STORE,VINTAGE,END,SPLIT,require,sha

START = '2021-12-10'
BATCH = '20261217T043422996724Z'
BATCH_SHA = 'fa317580c5d40c452b88db63c9729a3528846e1754df35d17147aa86abb0c257'
INPUT_SHA = '0edabd06d24e4cdbfcb6e86c9d9acf976b937439faa435a8e0a49b521a24f0d7'
REGISTER = ROOT/'docs/v70/GoldTrend_V7.0_数据精度与成交核验登记_20261217.md'
EXTENSION = ROOT/'docs/v70/GoldTrend_V7.0_五分钟交叉核验补充登记_20261217.md'
RULES = ['0b7a5509e5a9fd56f04f0718fc2a7a8f036c83316dac7bb5892f2be63e4e6d32',
         '7d839112a32bb8859c0a448a5b442b9a8204a1ad6a59a8cbe2ea601b043022e5']
COLS = ['open','high','low','close','shares']
SOURCES = ('tx','sina','em','yf')


def frozen():
    with closing(sqlite3.connect((STORE/'goldtrend.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        rows = [r for r in db.execute("""SELECT symbol,t,provider,o,h,l,c,shares,received,hash
            FROM quotes WHERE provider IN ('sina','tencent','minutes') AND t>? AND t<'2026-12-12'
            AND received<=? ORDER BY symbol,t,provider,hash""",(START,VINTAGE)) if r[0] in SYMS]
        events = {(s,d):kind for s,d,kind in db.execute("""SELECT symbol,day,kind FROM events
             WHERE day>? AND day<=? AND received<=? AND kind IN ('dividend','split')""",
             (START,END,VINTAGE)) if s in SYMS}
        receipts = {digest:key for key,digest in db.execute(
            'SELECT key,hash FROM receipts WHERE received<=?',(VINTAGE,))}
    require(sha256(json.dumps(rows).encode()).hexdigest()==INPUT_SHA,'vintage drift')
    require(len(events)==11 and events.get(('513100',SPLIT))=='split','actions')
    for digest in {r[-1] for r in rows}:
        require(sha(STORE/'raw'/(receipts[digest]+'_'+digest+'.raw'))==digest,'archived source file')
    daily,minutes = defaultdict(dict),defaultdict(dict)
    for s,d,p,*rest in rows:
        value = decode(rest[:5])
        require(value[0] in ('valid','zero'),s+d+' old data')
        if p=='minutes':
            key = s,d[:10]
            require(d[11:16] not in minutes[key] and d.endswith(':00'),'snapshot collision')
            minutes[key][d[11:16]] = value[1]
        else:
            dest = daily[s,d]
            source = 'tx' if p=='tencent' else 'sina'
            require(source not in dest,'snapshot collision')
            dest[source] = value
    return daily,minutes,events


def load(batch,digest,urls):
    folder = BASE/batch
    receipt = folder/'receipts.json'
    require(sha(receipt)==digest,'receipt changed')
    jobs = dict(urls)
    rows = json.loads(receipt.read_bytes())
    require(len(rows)==len(jobs) and {x['key'] for x in rows}==set(jobs),'receipt scope')
    out = {}
    for x in rows:
        key = x['key']
        require(x['url']==jobs[key] and x['done'][:10]>END,'receipt provenance')
        if 'error' in x:
            continue
        raw = folder/(key+'.raw')
        require(x['status']==200 and x['received'][:10]>END and x['sha256']==sha(raw),'raw receipt')
        out[key] = json.loads(raw.read_bytes())
    return out


@lru_cache(maxsize=32768, typed=True)
def tick(x):
    z = Decimal(str(x))*1000
    if not z.is_finite() or z<=0:
        raise ValueError('off tick')
    ticks = round(z)
    if ticks==0 or abs(z-ticks)>Decimal('.01'):
        raise ValueError('off tick')
    return ticks


def decode(values):
    if any(a is None for a in values):
        return 'missing',(None,)*5
    try:
        o,h,l,c = map(tick,values[:4])
    except (ValueError,ArithmeticError):
        return 'off_tick',(None,)*5
    v = values[4]
    if type(v)!=int or v<0 or not 0<l<=min(o,c)<=max(o,c)<=h:
        return 'invalid',(o,h,l,c,v)
    return ('valid' if v else 'zero'),(o,h,l,c,v)


def east(raw,s):
    obj = raw['data']
    require(obj['code']==s and obj['decimal']==3 and obj['market']==int(not s.startswith('1')),
            'Eastmoney metadata')
    prev = ''
    for item in obj['klines']:
        d,o,c,h,l,v,amount,*_ = item.split(',')
        require(d>prev,'duplicate/reversed Eastmoney time')
        prev = d
        yield d,decode((o,h,l,c,int(v)*100)),amount


def yahoo(raw,s,scale='1d'):
    obj = raw['chart']['result'][0]
    meta = obj['meta']
    require(meta['symbol']==s+('.SZ' if s.startswith('1') else '.SS') and meta['currency']=='CNY'
            and meta['exchangeTimezoneName']=='Asia/Shanghai' and meta['dataGranularity']==scale,
            'Yahoo metadata')
    bars = obj['indicators']['quote'][0]
    fields = ['open','high','low','close','volume']
    require(all(len(bars[k])==len(obj['timestamp']) for k in fields),'Yahoo field length')
    prev = ''
    for i,stamp in enumerate(obj['timestamp']):
        ts = datetime.fromtimestamp(stamp,SH)
        d = ts.strftime('%Y-%m-%d %H:%M:%S')
        require(d>prev,'duplicate/reversed Yahoo time')
        prev = d
        if scale=='1d':
            require(d[11:]=='09:30:00','Yahoo day convention')
            d = d[:10]
        status,b = decode([bars[k][i] for k in fields])
        if s=='513100' and d[:10]<SPLIT:
            status = 'split_scale'
        yield d,(status,b)


def compare(s,day,record,action=''):
    row = dict(symbol=s,day=day,event=action)
    for source in SOURCES:
        status,bar = record.get(source,('absent',(None,)*5))
        row[source] = status
        row.update({source+'_'+k:v for k,v in zip(COLS,bar)})
    tradable = (s,day)!=('513100',SPLIT)
    require((row['tx']=='valid')==tradable,'unexpected baseline gap '+s+day)
    tx = record['tx'][1] if tradable else (None,)*5
    agrees,conflict,flags = [],[],[]
    for source in SOURCES[1:]:
        state = row[source]
        delta = None
        if tradable and state=='valid':
            bar = record[source][1]
            delta = bar[4]-tx[4]
            gaps = [x-y for x,y in zip(bar[:4],tx[:4])]
            if any(gaps):
                conflict.append(source)
            else:
                agrees.append(source)
            row[source+'_max_tick_gap'] = max(map(abs,gaps))
        else:
            row[source+'_max_tick_gap'] = None
            if state not in ('absent','split_scale'):
                flags.append(source+'_'+state)
        row[source+'_volume_minus_tx'] = delta
    # A missing quote supplies no vote. A quoted conflict is never voted away.
    row.update(tradable=tradable,old='sina' in agrees,corroborated=bool(agrees),
               clear=bool(agrees) and not conflict,strict=bool(agrees) and not conflict and not flags,
               matches='|'.join(agrees),conflict='|'.join(conflict),flags='|'.join(flags))
    # Read-only comparison fields. Never fill missing or disputed days in a return path.
    for k in COLS[:4]:
        row['checked_'+k] = row['tx_'+k] if row['strict'] else None
    return row


def stats(rows):
    tradable = [z for z in rows if z['tradable']]
    out = dict(calendar=len(rows),tradable=len(tradable),conflict=sum(bool(x['conflict']) for x in tradable),
               warnings=sum(bool(x['flags']) for x in tradable))
    for field in ('old','corroborated','clear','strict'):
        out[field] = sum(z[field] for z in tradable)
    out['added_strict'] = sum(z['strict'] and not z['old'] for z in tradable)
    out['held_out'] = sum(z['old'] and not z['strict'] for z in tradable)
    for name in SOURCES[1:]:
        delta = [z[name+'_volume_minus_tx'] for z in tradable if z[name+'_volume_minus_tx'] is not None]
        q = [z for z in tradable if z[name]=='valid']
        out[name] = dict(status=dict(Counter(z[name] for z in tradable)),
                         exact_price=sum(z[name+'_max_tick_gap']==0 for z in q),
                         volume_equal=delta.count(0),within100=sum(abs(d)<=100 for d in delta),
                         rounded_to_tx=sum((z[name+'_shares']+50)//100*100==z['tx_shares'] for z in q))
    return out


def panel():
    require([sha(REGISTER),sha(EXTENSION)]==RULES,'registration changed')
    daily,minutes,events = frozen()
    raw = load(BATCH,BATCH_SHA,work())
    days = sorted(d for s,d in daily if s=='518880')
    require(len(days)==1212 and days[-1]==END,'calendar')
    calendar = set(days)
    for s in SYMS:
        for source,series in [('em',((d,b) for d,b,_ in east(raw['eastmoney101_'+s],s))),
                              ('yf',yahoo(raw['yahoo_'+s],s))]:
            for d,value in series:
                if d==START:
                    continue
                require(d in calendar and source not in daily[s,d],'unexpected extra date or repeat '+d)
                daily[s,d][source] = value
    rows = [compare(s,d,daily[s,d],events.get((s,d),'')) for d in days for s in SYMS]
    by_day = defaultdict(list)
    for x in rows:
        by_day[x['day']].append(x)
    summary = dict(total=stats(rows),symbols={s:stats([z for z in rows if z['symbol']==s]) for s in SYMS},
                   common={k:sum(all(z[k] for z in group) for group in by_day.values())
                           for k in ('tradable','old','corroborated','clear','strict')})
    return rows,summary,minutes,raw
