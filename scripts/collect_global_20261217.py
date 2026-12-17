"""GoldTrend V7.0 G01, 20261217. Archive only public policy and FX responses."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]/'local_audit'/'global'/'inputs'
URLS = {
    'fx': 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip',
    'policy': 'https://data.bis.org/static/bulk/WS_CBPOL_csv_flat.zip',
}


def get(folder, key, url):
    receipt = {'url':url}
    try:
        with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=115) as resp:
            data = resp.read(64_000_000)
            receipt.update(received=datetime.now(timezone.utc).isoformat(),
                           url_final=resp.geturl(),bytes=len(data),sha256=sha256(data).hexdigest())
        path = folder/(key+('.html' if key=='h10' else '.zip'))
        with path.open('xb') as f:
            f.write(data)
        if key=='h10':
            if (b'Chinese yuan per U.S. dollar' not in data or b'10-DEC-21' not in data
                    or b'11-DEC-26' not in data):
                raise ValueError('unexpected H10 document')
            return receipt
        with ZipFile(path) as z:
            if z.testzip() is not None:
                raise ValueError('CRC error')
            receipt['files'] = z.namelist()
    except Exception as e:
        receipt['error'] = str(e)
    return receipt


def main():
    folder = ROOT/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    print(folder,flush=True)
    sources = ({'bis_fx':'https://data.bis.org/static/bulk/WS_XRU_csv_flat.zip'}
               if sys.argv[1:]==['--bis-fx'] else URLS)
    if sys.argv[1:]==['--h10']:
        sources = {'h10':'https://www.federalreserve.gov/releases/h10/hist/dat00_ch.htm'}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {key:pool.submit(get,folder,key,url) for key,url in sources.items()}
        info = {k:job.result() for k,job in jobs.items()}
    with (folder/'manifest.json').open('x',encoding='utf8') as f:
        json.dump(info,f,indent=2)
    print(info)
    if any('error' in v for v in info.values()):
        raise SystemExit('Partial collection, review before use')


if __name__=='__main__':
    main()
