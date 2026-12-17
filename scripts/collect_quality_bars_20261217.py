"""Q01, 20261217. Five-minute public snapshot, no credentials or live paths."""
from datetime import datetime,timezone
import argparse
import json
from collect_quality_20261217 import BASE,SYMS,SH,fetch,work


def jobs(limit=12500):
    url = dict(work())['eastmoney5_513100']
    for s in SYMS:
        sec = ('0.' if s.startswith('1') else '1.')+s
        yield 'eastmoney5_'+s,url.replace('1.513100',sec).replace('20261130','20260101').replace('lmt=2500','lmt='+str(limit))


def recent(yahoo=False):
    # Bound requests to a short window when year-long history isn't available.
    if yahoo:
        begin = int(datetime(2026,11,1,tzinfo=SH).timestamp())
        for key,url in work():
            if key.startswith('yahoo_'):
                yield key.replace('yahoo_','yahoo5_'),url.replace('interval=1d','interval=5m').replace(
                    'period1=1639065600','period1='+str(begin))
        return
    for key,url in jobs(2500):
        yield key,url.replace('beg=20260101','beg=20261101')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=12500,choices=(2500,12500))
    parser.add_argument('--recent',action='store_true')
    parser.add_argument('--yahoo',action='store_true')
    args = parser.parse_args()
    folder = BASE/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    print(folder,flush=True)
    results = [fetch(job,folder) for job in (recent(args.yahoo) if args.recent or args.yahoo else jobs(args.limit))]
    with (folder/'receipts.json').open('x',encoding='utf8') as f:
        json.dump(results,f,indent=2)
    if not any(x.get('rows') for x in results):
        raise SystemExit(1)
