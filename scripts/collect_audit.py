"""Fetch public, unadjusted daily observations into local, immutable snapshots."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone, timedelta
from hashlib import sha256
import json
from pathlib import Path
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "local_audit" / "raw"
START = {"518880":2013,"513100":2013,"510880":2007,"159985":2019,"511260":2017,
         "511360":2020,"159934":2013,"510300":2012,"510050":2005,"159915":2011}
CN = timezone(timedelta(hours=8))

def jobs(end, recent):
    for s, first in START.items():
        symbol = ("sz" if s.startswith("1") else "sh")+s
        for y in range(max(first,(end-timedelta(days=10)).year) if recent else first, end.year+1):
            last = min(date(y,12,31),end)
            yield f'tencent_{s}_{y}', ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='
                     f'{symbol},day,{y}-01-01,{last},350,')
        yield 'sina_'+s, ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
                 f'CN_MarketData.getKLineData?symbol={symbol}&scale=240&ma=no&datalen=1023')
    yield 'fed_rates','https://www.federalreserve.gov/monetarypolicy/openmarket.htm'

def extra(end):
    for s in list(START)[:6]:
        symbol = ("sz" if s.startswith("1") else "sh")+s
        yield 'minutes_'+s, ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
                 f'CN_MarketData.getKLineData?symbol={symbol}&scale=5&ma=no&datalen=1023')
    for code in ['DFEDTARU','NASDAQ100','DEXCHUS']:
        yield 'fred_'+code,f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={code}&cosd=2000-01-01&coed={end}'

def distributions():
    for s in START:
        yield 'actions_'+s, f'https://fundf10.eastmoney.com/fhsp_{s}.html'

def get(job):
    key,url=job
    for attempt in range(2):
        try:
            time.sleep(.3+attempt)
            req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
            with urllib.request.urlopen(req,timeout=18) as response:
                data=response.read(5000000)
            if key.startswith('tencent'):
                obj=json.loads(data)
                if obj.get('code')!=0 or not obj.get('data'): raise ValueError('unavailable')
            elif key.startswith(('sina','minutes')):
                if not isinstance(json.loads(data),list): raise ValueError('not a series')
            elif key.startswith('fred'):
                if key[5:].encode() not in data[:60]: raise ValueError('missing CSV')
            elif key.startswith('actions'):
                if '除息日' not in data.decode('utf8') or key[8:].encode() not in data:
                    raise ValueError('missing distribution table')
            elif b'Federal Reserve' not in data: raise ValueError('missing table')
            digest=sha256(data).hexdigest()
            dest=RAW/(key+'_'+digest+'.raw')
            if not dest.exists():
                with dest.open('xb') as f: f.write(data)
            return dict(key=key,url=url,sha256=digest,received=datetime.now(CN).isoformat())
        except Exception as e:
            error=str(e)
    return dict(key=key,url=url,error=error)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--extra',action='store_true',help='only intraday and macro inputs')
    p.add_argument('--actions',action='store_true',help='only fund actions')
    p.add_argument('--recent',action='store_true',help='current year and rolling feeds only')
    now=datetime.now(CN)
    closed=now.date()-timedelta(days=int(now.hour<19))
    p.add_argument('--through',type=date.fromisoformat,default=closed)
    args=p.parse_args()
    if args.through>closed: p.error('only closed sessions after 19:00 China time')
    RAW.mkdir(exist_ok=True,parents=True)
    work=[] if args.extra or args.actions else list(jobs(args.through,args.recent))
    if not args.actions:
        work.extend(extra(args.through))
    if not args.extra:
        work.extend(distributions())
    print(len(work),'requests',flush=True)
    with ThreadPoolExecutor(4) as pool:
        rows=list(pool.map(get,work))
    stamp=datetime.now(CN).strftime('%Y%m%dT%H%M%S%f')
    with (RAW/(stamp+'.json')).open('x',encoding='utf8') as f:
        json.dump(dict(through=str(args.through),rows=rows),f,indent=2)
    print('saved',sum('sha256' in x for x in rows),'failed',[(x['key'],x['error']) for x in rows if 'error' in x])
