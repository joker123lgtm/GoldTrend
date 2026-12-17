"""GoldTrend V7.0 Q01. Public ETF prices only. Isolated receipts, no database access."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.request import Request,urlopen
from urllib.parse import urlencode

SH = timezone(timedelta(hours=8))
SYMS = ('518880','513100','510880','159985','511260')
BASE = Path(__file__).resolve().parents[1]/'local_audit'/'quality'/'receipts'


def work():
    def stamp(d):
        return int(datetime.fromisoformat(d).replace(tzinfo=SH).timestamp())
    for s in SYMS:
        name = s+('.SZ' if s.startswith('1') else '.SS')
        yield 'yahoo_'+s,'https://query1.finance.yahoo.com/v8/finance/chart/'+name+'?'+urlencode(
            dict(interval='1d',period1=stamp('2021-12-10'),period2=stamp('2026-12-12'),
                 events='div,splits,capitalGains',includeAdjustedClose='true'))
    for s,period in [('513100',5),('513100',1)]+[(s,101) for s in SYMS]:
        sec = ('0.' if s.startswith('1') else '1.')+s
        params = dict(secid=sec,klt=period,fqt=0,beg='20211210' if period==101 else '20261130',
                      end='20261211',lmt=2500,fields1='f1,f2,f3,f4,f5,f6',
                      fields2='f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61')
        yield f'eastmoney{period}_{s}','https://push2his.eastmoney.com/api/qt/stock/kline/get?'+urlencode(params)


def fetch(job,folder):
    name,url = job
    time.sleep(.5)
    meta = dict(key=name,url=url)
    try:
        req = Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'})
        with urlopen(req,timeout=16) as res:
            data = res.read(3_000_001)
            meta.update(received=datetime.now(SH).isoformat(),status=res.status)
        if len(data)>3_000_000:
            raise ValueError('unexpected file size')
        with (folder/(name+'.raw')).open('xb') as f:
            f.write(data)
        meta.update(sha256=sha256(data).hexdigest(),size=len(data))
        obj = json.loads(data)
        if name.startswith('yahoo'):
            count = len(obj['chart']['result'][0]['timestamp'])
        else:
            count = len(obj['data']['klines'])
        if not count:
            raise ValueError('empty response')
        meta['rows'] = count
    except Exception as exc:
        meta.update(error=type(exc).__name__+' '+str(exc)[:160])
    meta['done'] = datetime.now(SH).isoformat()
    print(name,meta.get('rows',meta.get('error')),flush=True)
    with (folder/(name+'.json')).open('x',encoding='utf8') as f:
        json.dump(meta,f,indent=2)
    return meta


def main():
    folder = BASE/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    print(folder,flush=True)
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda job:fetch(job,folder),work()))
    with (folder/'receipts.json').open('x',encoding='utf8') as f:
        json.dump(results,f,indent=2)
    if not any(x.get('rows') for x in results):
        raise SystemExit(1)


if __name__=='__main__':
    main()
