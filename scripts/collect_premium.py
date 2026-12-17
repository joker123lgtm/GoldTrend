"""GoldTrend V7.0 N01. Save public 513100 announcements and per-unit NAV, no accounts."""
import hashlib
import json
import math
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'local_audit' / 'premium'
CN = timezone(timedelta(hours=8))
PAGES = {
    'notice':'https://api.fund.eastmoney.com/f10/JJGG?fundcode=513100&pageIndex={}&pageSize=100&type=0',
    'nav':'https://api.fund.eastmoney.com/f10/lsjz?fundCode=513100&pageIndex={}&pageSize=20&startDate=2026-11-23&endDate=2026-12-11',
}


def unpack(body, key, i):
    obj = json.loads(body)
    if obj['ErrCode'] or int(obj['PageIndex']) != i:
        raise ValueError('bad page')
    rows = obj['Data'] if key == 'notice' else obj['Data']['LSJZList']
    n, size = int(obj['TotalCount']), int(obj['PageSize'])
    lo = 500 if key == 'notice' else 10
    if not (20 <= size <= 100 and lo <= n <= 10000 and
            len(rows) == min(size, n-(i-1)*size)):
        raise ValueError((key,i,n,size,len(rows)))
    return rows, n, size


def get(url, key, i):
    request = Request(url, headers={'User-Agent':'Mozilla/5.0','Referer':'https://fundf10.eastmoney.com/'})
    for attempt in range(3):
        try:
            time.sleep(.25 + attempt)
            with urlopen(request, timeout=16) as stream:
                if stream.geturl() != url:
                    raise ValueError('unexpected redirect')
                data = stream.read(2_000_000)
            rows,n,size = unpack(data,key,i)
            return data, n, size
        except Exception:
            if attempt == 2:
                raise


def verify(folder):
    manifest = json.loads((folder/'manifest.json').read_bytes())
    result = {}
    for key, url in PAGES.items():
        pages = manifest[key]
        records = []
        for i, item in enumerate(pages,1):
            data = (folder/f'{key}_{i:03d}.json').read_bytes()
            if item['url'] != url.format(i) or hashlib.sha256(data).hexdigest() != item['digest']:
                raise ValueError('source hash ' + key)
            rows,n,size = unpack(data,key,i)
            if n != pages[0]['total'] or len(pages) != math.ceil(n/size):
                raise ValueError('incomplete or changing pagination')
            records.extend(rows)
        idkey = 'ID' if key=='notice' else 'FSRQ'
        if len({r[idkey] for r in records}) != len(records) or len(records) != pages[0]['total']:
            raise ValueError('missing or duplicate record ' + key)
        if key == 'notice' and any(r['FUNDCODE'] != '513100' for r in records):
            raise ValueError('unexpected fund')
        result[key] = records
    return result


def main():
    folder = OUT/'input'/datetime.now(CN).strftime('%Y%m%dT%H%M%S%f')
    folder.mkdir(parents=True)
    manifest = {}
    print(folder, flush=True)
    for key, template in PAGES.items():
        manifest[key] = []
        i = 0
        while True:
            i += 1
            url = template.format(i)
            body, n, size = get(url,key,i)
            stamp = datetime.now(CN).isoformat()
            with (folder/f'{key}_{i:03d}.json').open('xb') as f:
                f.write(body)
            manifest[key].append(dict(url=url, received=stamp, total=n, digest=hashlib.sha256(body).hexdigest()))
            with (folder/'received.jsonl').open('a',encoding='utf-8') as f:
                f.write(json.dumps(manifest[key][-1])+'\n')
            if i*size>=n:
                break
        print(key, i, n, flush=True)
    with (folder/'manifest.json').open('x',encoding='utf8') as f:
        json.dump(manifest, f, indent=2)
    print({k:len(v) for k,v in verify(folder).items()})


if __name__ == '__main__':
    main()
