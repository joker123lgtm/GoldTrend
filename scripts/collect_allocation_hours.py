"""GoldTrend V7.0 A02, 20261215. Archive public 60-minute bars separately."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import time
import urllib.request

from collect_audit import CN
import replay_attribution as r

ROOT = r.STORE/'allocation_hours'
SYMBOLS = r.SYMBOLS[:5]
PROTOCOL = r.ROOT/'docs/v70/GoldTrend_V7.0_主仓执行核验登记_20261215.md'
PIN = '6d8a480af51dcb58b88674b82a98655bf8458c2feea3f1a59f67c189a0321dcf'


def url(s):
    code = ('sz' if s.startswith('1') else 'sh')+s
    return ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
            f'CN_MarketData.getKLineData?symbol={code}&scale=60&ma=no&datalen=1023')


def collect():
    r.require(r.sha(PROTOCOL)==PIN,'review A02 registration')
    path = ROOT/'input'/datetime.now(CN).strftime('%Y%m%dT%H%M%S%f')
    path.mkdir(parents=True,exist_ok=False)
    record = dict(protocol=PIN,collector=r.sha(Path(__file__)),quotes={})
    print(path, flush=True)
    for s in SYMBOLS:
        time.sleep(.35)
        info = record['quotes'][s] = dict(url=url(s))
        try:
            req = urllib.request.Request(url(s),headers={'User-Agent':'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=15) as response:
                body = response.read(5_000_000)
            info.update(received=datetime.now(CN).isoformat(),sha256=hashlib.sha256(body).hexdigest())
            with (path/(s+'.raw')).open('xb') as f:
                f.write(body)
            bars = json.loads(body)
            r.require(isinstance(bars,list) and bars,'no series')
            print(s,len(bars),bars[0]['day'],bars[-1]['day'],flush=True)
        except (ValueError,OSError,KeyError,TypeError) as e:
            info['error'] = str(e)
            print(s,str(e),flush=True)
    with (path/'manifest.json').open('x',encoding='utf8') as f:
        json.dump(record,f,indent=2,ensure_ascii=False)
    r.require(not any('error' in x for x in record['quotes'].values()),'incomplete snapshot')


if __name__=='__main__':
    collect()
