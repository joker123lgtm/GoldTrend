"""V7.0 R03. Reconstruct the 2026-12-18 close from pinned local non-account inputs only."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
import json
from math import isfinite
from pathlib import Path
import re
from xml.etree import ElementTree

PAIR = Path(__file__).resolve().parents[3] / 'GoldTrend_PaperPair'
CN = timezone(timedelta(hours=8))
START, ASOF, NEXT = '2026-12-11', '2026-12-18', '2026-12-21'
SYMBOLS = ('518880', '513100', '510880', '159985', '511260', '511360')
SEED = '6c5851864fc52e44b3dad2ca97eb5a3aa491b364ba4921126fe0ac55c92083cb'
CAL = 'c664998ffa0356f9ad7d877d95b6f24480237239a08911b74be16399c81d13ff'
HIST = '3c6f8e49b4943d320351b5d1fea05ddb940dad6c2c07e36b59db3ceb6b13ad52'
MANIFESTS = {
    '20261214-184502-121606': '04c8f5d68981fe3e2eadb2f9c5a4aa07c399ad9d83ba2a9320f68af702b93caa',
    '20261215-184502-203580': '37c8754c9f5de756e1cdfdacab026c245a9501030de2c6fdc46a1cf0fa6428a1',
    '20261216-184502-384587': 'ef5b4a65e484ed510574f123a4c98b530b89737ffaaed0025ee509a4b39049aa',
    '20261217-184502-107236': 'a512bea043b4165041301f00b0e8e7a0996ce22caef8c195c73bc6eb2d0cc897',
    '20261218-184501-355493': 'a9f433ef1f58174c99e98ed69abf56b3dba0df714d4719824a2fec807482e7a2',
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pinned(path, expected):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, 'changed source: '+path.name)
    return raw


def stamp(ts, started):
    seen = datetime.fromisoformat(ts)
    require(seen.utcoffset() == timedelta(hours=8) and seen.date() == started.date()
            and started <= seen <= datetime.now(CN) and seen.date().isoformat() <= ASOF,
            'unexpected local receipt time')
    return seen


def fomc(raw, seen):
    """Fail closed on any post-seed statement. This witness never estimates policy."""
    require(b'<!DOCTYPE' not in raw.upper(), 'invalid RSS')
    dates = []
    for item in ElementTree.fromstring(raw).findall('channel/item'):
        if item.findtext('title', '').strip().lower() != 'federal reserve issues fomc statement':
            continue
        when = parsedate_to_datetime(item.findtext('pubDate')).astimezone(CN)
        require(when <= seen, 'future policy time')
        dates.append(when)
    require(dates and max(dates).isoformat() == '2026-12-10T03:00:00+08:00',
            'new or missing FOMC statement: review policy')
    return max(dates).isoformat()


def actions(raw, symbol):
    """Read only post-seed dividends. Unexpected changes or splits require review."""
    page = raw.decode('utf-8-sig')
    require(symbol in page and '除息日' in page and '折算日' in page and
            ('暂无分红' in page or '派现金' in page), 'fund action page mismatch')
    events = {}
    for tr in re.findall(r'<tr\b.*?</tr>', page, re.S|re.I):
        fields = [unescape(re.sub(r'<[^>]*>', '', x)).strip() for x in
                  re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S|re.I)]
        if not fields or not re.fullmatch(r'\d{4}年', fields[0]):
            continue
        require(len(fields) >= 2, 'unexpected action')
        if fields[1] <= START and (len(fields) < 5 or fields[2] <= START):
            continue
        require(len(fields) == 5 and symbol in ('511260','510880'), 'review split or action')
        ex, pay = (date.fromisoformat(fields[i]).isoformat() for i in (2,4))
        cash = re.fullmatch(r'每([\d.]+)份派现金([\d.]+)元', fields[3].replace(' ', ''))
        require(cash and pay >= ex > START and ex not in events and Decimal(cash[1]) > 0,
                'invalid dividend')
        amount = float(Decimal(cash[2])/Decimal(cash[1]))
        require(0 < amount < 10, 'invalid payment')
        events[ex] = dict(pay=pay, amount=amount)
    return events


def quote(sina, tencent, sym, days, previous):
    code = ('sz' if sym.startswith('1') else 'sh') + sym
    a = json.loads(sina)
    b = json.loads(tencent)['data'][code]['day']
    require([r['day'] for r in a] == days == [r[0] for r in b], 'price calendar '+sym)
    left = [float(a[-1][k]) for k in ('open','high','low','close','volume')]
    right = [float(b[-1][i]) for i in (1,3,4,2,5)]
    right[-1] *= 100
    for row in (left,right):
        o,h,l,c,v = row
        require(all(isfinite(x) for x in row) and v > 0 and 0 < l <= min(o,c) <= max(o,c) <= h,
                'bad price or volume '+sym)
    require(abs(float(a[-2]['close'])-previous) <= .00100001 and
            abs(float(b[-2][2])-previous) <= .00100001, 'revised close '+sym)
    gap = max(abs(x-y) for x,y in zip(left[:4],right[:4]))
    volume_gap = abs(round(left[-1])-round(right[-1]))
    require(gap <= .00100001 and volume_gap <= max(100,left[-1]*.001), 'source conflict '+sym)
    return (left[0],left[3],round(left[4])),dict(ohlc_gap=gap, share_gap=volume_gap)


def load_inputs():
    """Return raw model inputs plus verifiable provenance. No market or account writes."""
    seed = json.loads(pinned(PAIR/'app/seed.json',SEED))
    cal = json.loads(pinned(PAIR/'app/2026.json',CAL))
    hist, changes = seed['bars'], seed['changes']
    require(seed['asof'] == START == hist[-1][0] and len(hist) == 340 and
            max(changes) <= START and cal == sorted(set(cal)), 'bad seed/calendar')
    dates = [d for d in cal if START < d <= ASOF]
    require(len(dates) == len(MANIFESTS) and cal[cal.index(ASOF)+1] == NEXT, 'next session')
    evidence = dict(seed=dict(path='GoldTrend_PaperPair/app/seed.json',sha256=SEED,asof=START),
                    calendar=dict(path='GoldTrend_PaperPair/app/2026.json',sha256=CAL),
                    symbols=list(SYMBOLS), history_sha256=HIST, batches=[],
                    limitations=['335 seed sessions, no per-row publication times',
                                 'five dual-source sessions, local receipt times only',
                                 'no live halt, auction or queue evidence from these files'])
    events = {}
    names = {p+s for p in ('sina','tencent','east') for s in SYMBOLS} | {'Fed.xml'}
    for day,(name,digest) in zip(dates,MANIFESTS.items()):
        folder = PAIR/'data/sources'/name
        started = datetime.strptime(name,'%Y%m%d-%H%M%S-%f').replace(tzinfo=CN)
        require(started.date().isoformat() == day and started.hour >= 16, 'receipt batch')
        manifest = json.loads(pinned(folder/'manifest.json',digest))
        require(set(manifest) == names, 'receipt coverage')
        raw, times = {}, {}
        for key, ref in manifest.items():
            times[key] = stamp(ref['time'],started)
            raw[key] = pinned(folder/key,ref['sha256'])
        fed = fomc(raw['Fed.xml'],times['Fed.xml'])
        days = cal[cal.index(day)-64:cal.index(day)+1]
        rows, checks, known = [], {}, {}
        for j,s in enumerate(SYMBOLS):
            item, checks[s] = quote(raw['sina'+s],raw['tencent'+s],s,days,hist[-1][2][j])
            rows.append(item)
            for ex, action in actions(raw['east'+s],s).items():
                known.setdefault(ex,{})[s] = action
        require(all(known.get(d)==a for d,a in events.items()), 'changed corporate action')
        events = known
        hist.append([day,*map(list,zip(*rows))])
        evidence['batches'].append(dict(day=day,folder='GoldTrend_PaperPair/data/sources/'+name,
                manifest_sha256=digest, receipts=manifest, latest_statement=fed,
                last_received=max(times.values()).isoformat(), quotes=checks, events=known))
    hist = hist[-340:]
    require([x[0] for x in hist] == sorted(set(x[0] for x in hist)) and
            [x[0] for x in hist if x[0]>='2026-01-01'] == [d for d in cal if d<=ASOF],
            'history dates')
    require(sha256(json.dumps(hist,separators=(',',':')).encode()).hexdigest()==HIST,
            'history mismatch')
    require(events == {'2026-12-22':{'511260':dict(pay='2026-12-23',amount=2.0381)}} and
            sum(v for d,v in changes.items() if hist[-64][0]<d<=ASOF)==50, 'events/policy mismatch')
    return dict(hist=hist, changes=changes, events=events, nextday=NEXT,
                turn=NEXT[:7]!=ASOF[:7], evidence=evidence)
