"""Local evidence store. No strategy imports, trading, orders, or backtest selection."""
from contextlib import closing
import csv
from datetime import date, datetime, timedelta
from hashlib import sha256
import html
import json
import math
from pathlib import Path
import re
import sqlite3

from collect_audit import CN, RAW, ROOT, START

DB = RAW.parent / 'goldtrend.sqlite'
WORK = ROOT.parents[1]
CROSS = ROOT / 'GoldTrend_V5.3/knowledge/20261208-cross-asset/quality'
FAMILY = ['gold','nasdaq','cn_equity','soymeal','gov_bond','short_credit',
          'gold','cn_equity','cn_equity','cn_equity']
PAIR = WORK / 'GoldTrend_PaperPair'
OLD = WORK / 'GoldTrend'


def digest(b):
    return sha256(b).hexdigest()


def parse_quotes(key, data, cutoff):
    source, s, *_ = key.split('_')
    obj = json.loads(data)
    if source == 'tencent':
        code = ('sz' if s.startswith('1') else 'sh')+s
        records = ((r[0], r[1], r[3], r[4], r[2], r[5]) for r in obj['data'][code]['day'])
    else:
        records = ((r['day'],r['open'],r['high'],r['low'],r['close'],r['volume']) for r in obj)
    seen = set()
    for stamp, *vals in records:
        day = date.fromisoformat(stamp[:10]).isoformat()
        if day > cutoff:
            continue
        if source == 'minutes':
            datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')
        elif day != stamp:
            raise ValueError('bad day')
        if stamp in seen:
            raise ValueError(f'duplicate {key} {stamp}')
        seen.add(stamp)
        o,h,l,c,v = map(float,vals)
        if not (all(map(math.isfinite,[o,h,l,c,v])) and 0 < l <= min(o,c) <= max(o,c) <= h and v>=0):
            yield stamp, None
            continue
        yield stamp, (s,stamp,source,o,h,l,c,round(v*(100 if source=='tencent' else 1)))


def fed(data):
    page=data.decode('utf8')
    for year,table in re.findall(r'<h4[^>]*>\s*(20\d\d)\s*</h4>.*?<table\b[^>]*>(.*?)</table>',page,re.S):
        for row in re.findall(r'<tr[^>]*>(.*?)</tr>',table,re.S):
            fields=[html.unescape(re.sub('<[^>]+>','',v)).strip() for v in re.findall('<td[^>]*>(.*?)</td>',row,re.S)]
            if not fields:
                continue
            m,d=fields[0].split()[:2]
            month='_ January February March April May June July August September October November December'.split().index(m)
            day=date(int(year),month,int(d.strip('*'))).isoformat()
            yield day,json.dumps(fields[1:])


def actions(data):
    page=data.decode('utf8')
    found=0
    for row in re.findall(r'<tr\b.*?</tr>',page,re.S|re.I):
        cells=[html.unescape(re.sub('<[^>]+>','',v)).strip() for v in re.findall('<td[^>]*>(.*?)</td>',row,re.S|re.I)]
        if not cells or not re.fullmatch(r'\d{4}年',cells[0]):
            continue
        found+=1
        if len(cells)==5:
            m=re.fullmatch(r'每([\d.]+)份派现金([\d.]+)元',cells[3].replace(' ',''))
            if not m or cells[4]<cells[2]:
                raise ValueError(cells)
            yield date.fromisoformat(cells[2]).isoformat(),'dividend',dict(
                record_date=cells[1],payable_date=cells[4],distribution_cny_per_unit=float(m[2])/float(m[1]))
        elif len(cells)==4:
            ratio=float(cells[3].split(':')[1])
            yield date.fromisoformat(cells[1]).isoformat(),'split' if ratio>1 else 'consolidation',dict(
                new_units_per_old=ratio,precision='vendor rounded')
        else:
            raise ValueError(cells)
    if not found and '暂无分红' not in page:
        raise ValueError('no action table')


def ingest(db):
    for path in sorted(RAW.glob('*.json')):
        batch=json.loads(path.read_bytes())
        cutoff=date.fromisoformat(batch['through']).isoformat()
        if cutoff>(datetime.now(CN)-timedelta(hours=19)).date().isoformat():
            raise ValueError('intraday leakage')
        for row in batch['rows']:
            k=row['key']
            if 'error' in row:
                db.execute('INSERT OR IGNORE INTO failures VALUES(?,?,?)',(path.name,k,row['error']))
                continue
            h,ts=row['sha256'],row['received']
            if cutoff>(datetime.fromisoformat(ts).astimezone(CN)-timedelta(hours=19)).date().isoformat():
                raise ValueError('cutoff after receipt')
            data=(RAW/f'{k}_{h}.raw').read_bytes()
            if digest(data)!=h:
                raise ValueError(f'corrupt {k}')
            if not db.execute('INSERT OR IGNORE INTO receipts VALUES(?,?,?,?,?)',
                              (k,h,row['url'],ts,cutoff)).rowcount:
                continue
            if k=='fed_rates':
                rates=list(fed(data))
                if not rates:
                    raise ValueError('empty Fed table')
                for day,detail in rates:
                    if day<=cutoff:
                        db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)',
                                   ('USD',day,'fed_table',detail,row['url'],h,ts))
            elif k.startswith('actions_'):
                for day,kind,detail in actions(data):
                    if day<=cutoff:
                        db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)',
                                   (k[8:],day,kind,json.dumps(detail,sort_keys=True),row['url'],h,ts))
            elif k.startswith('fred_'):
                for day,value in list(csv.reader(data.decode('utf-8-sig').splitlines()))[1:]:
                    if day<=cutoff and value not in ('','.'):
                        if not math.isfinite(float(value)):
                            raise ValueError(k)
                        db.execute('INSERT OR IGNORE INTO macro VALUES(?,?,?,?,?)',
                                   (k[5:],date.fromisoformat(day).isoformat(),float(value),ts,h))
            else:
                for stamp,quote in parse_quotes(k,data,cutoff):
                    if quote is None:
                        db.execute('INSERT OR IGNORE INTO issues VALUES(?,?,?,?)',(k,stamp,'invalid OHLCV',h))
                    else:
                        db.execute('INSERT OR IGNORE INTO quotes VALUES(?,?,?,?,?,?,?,?,?,?)',(*quote,ts,h))


def local_events(db,now):
    for file,kind,field in [('confirmed_corporate_actions.csv',None,'record_or_conversion_date'),
                            ('510300_cash_distributions_vendor_checked.csv','dividend','ex_date')]:
        content=(CROSS/file).read_bytes()
        for row in csv.DictReader(content.decode('utf-8-sig').splitlines()):
            db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)',
                       (row['symbol'],row[field],kind or row['kind'],json.dumps(row,sort_keys=True),
                        file,digest(content),now))
    for day,notice in [('2026-09-17','CVNO'),('2026-12-01','6PLR'),('2026-12-11','5ZIM')]:
        url=(f'https://www.sse.com.cn/disclosure/fund/announcement/c/new/{day}/'
             f'513100_{day.replace("-","")}_{notice}.pdf')
        db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)',
                   ('513100',day,'halt','open to 10:30 Asia/Shanghai',url,digest(url.encode()),now))


def paper(db,now):
    for file in [OLD/'paper.py',PAIR/'app/model.py',PAIR/'app/cash_rule.py',PAIR/'app/runner.py',
                 PAIR/'app/feeds.py',PAIR/'app/supplement.json',PAIR/'app/seed.json',
                 *sorted((ROOT/'docs/v70').glob('*.csv'))]:
        name=file.relative_to(WORK).as_posix()
        h=digest(file.read_bytes())
        db.execute('INSERT OR IGNORE INTO frozen VALUES(?,?,?)',(name,h,now))
        if db.execute('SELECT hash FROM frozen WHERE name=?',(name,)).fetchone()[0]!=h:
            raise ValueError(f'Frozen input changed, review separately: {name}')
    for account,file,sql in [
        ('PAIR',PAIR/'data/paper_pair.sqlite','SELECT day,payload FROM sessions ORDER BY day'),
        ('V50',OLD/'paper.sqlite','SELECT * FROM ledger LEFT JOIN execution_audit USING(date) ORDER BY date')]:
        with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro',uri=True)) as src:
            src.row_factory=sqlite3.Row
            src.execute('PRAGMA query_only=ON')
            if src.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                raise ValueError(file)
            for row in src.execute(sql):
                obj=json.loads(row['payload']) if account=='PAIR' else dict(row)
                raw=json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False)
                day=row[0]
                if account=='PAIR' and (day!=obj['day'] or obj['plan']['source']!=day):
                    raise ValueError('plan date')
                db.execute('INSERT OR IGNORE INTO paper VALUES(?,?,?,?,?,?,?)',
                           (account,day,obj['mode'],obj.get('time',obj.get('recorded_at')),now,
                            digest(raw.encode()),raw))


def summary(db):
    def query(sql):
        cur=db.execute(sql)
        return [dict(zip([c[0] for c in cur.description],row)) for row in cur]
    db.execute('DROP TABLE IF EXISTS temp.coverage')
    db.execute('CREATE TEMP TABLE coverage AS SELECT * FROM daily')
    out={}
    seed=json.loads((PAIR/'app/seed.json').read_bytes())['bars']
    snapshots={(s,t):(o,c,v) for s,t,o,c,v in db.execute(
        "SELECT symbol,t,o,c,shares FROM latest_quotes WHERE provider='tencent'")}
    mismatches=[]
    for day,opens,closes,volumes in seed:
        for j,s in enumerate(list(START)[:6]):
            obs=snapshots.get((s,day))
            if (not obs or abs(obs[0]-opens[j])>.000500001 or
                    abs(obs[1]-closes[j])>.000500001 or abs(obs[2]-volumes[j])>50):
                mismatches.append([s,day])
    out['seed_check']={'compared':6*len(seed),'missing_or_different':mismatches}
    out['coverage']=query("""SELECT symbol, family, role,min(day) first,max(day) last,count(*) n,
        sum(price_check='matched') matched,sum(price_check='single') single,
        sum(price_check='conflict') conflicts,sum(price_check='no_volume') no_volume,
        sum(volume_gap>50) volume_flags FROM coverage JOIN instruments USING(symbol) GROUP BY symbol""")
    out['time']=query("""SELECT count(*) asset_days,count(distinct day) dates,
        sum(price_check='matched') matched,sum(price_check='conflict') conflicts,
        sum(day<'2018-01-02') before_baseline FROM coverage""")[0]
    out['joint']=query("""SELECT n_assets,count(*) days,sum(verified=n_assets) matched_days FROM (
        SELECT day,count(*) n_assets,sum(price_check='matched') verified FROM coverage
        JOIN instruments USING(symbol) WHERE role='core' GROUP BY day) GROUP BY n_assets""")
    out['events']=query('SELECT kind,count(*) n,min(day) first,max(day) last FROM event_keys GROUP BY kind')
    out['fed_periods']=query('SELECT direction,count(distinct episode) episodes,count(*) events FROM fed_cycles GROUP BY direction')
    out['price_and_volume']=query("""SELECT count(*) n FROM coverage WHERE price_check='matched' AND volume_gap<=50""")[0]['n']
    db.execute('DROP TABLE IF EXISTS temp.slots_review')
    db.execute('CREATE TEMP TABLE slots_review AS SELECT * FROM opening_coverage')
    out['opening_review']=query("""SELECT symbol,count(*) dates_without_0935 FROM slots_review
        WHERE bar0935 IS NULL GROUP BY symbol""")
    out['opening_status']=query("""SELECT status,count(*) asset_days,count(price_match) comparable,
        sum(price_match IS 1) matched FROM slots_review GROUP BY status""")
    out['ledger_conflicts']=query("""SELECT account,day,versions FROM ledger_days
        WHERE versions>1 ORDER BY day,account""")
    out['paper_checks']=query("""SELECT status,count(*) n FROM fills_check GROUP BY status""")
    out['intraday']=query("""SELECT symbol,count(*) n,count(distinct substr(t,1,10)) days,
        sum(substr(t,12,5)='09:35') first_slots,min(t) first,max(t) last
        FROM latest_quotes WHERE provider='minutes' GROUP BY symbol""")
    out['paper']=query('SELECT account,mode,count(distinct day) days,max(day) last FROM paper GROUP BY account,mode')
    out['paired']=query("""SELECT count(distinct day) paired_days,
        coalesce(sum(witnessed),0) witnessed,coalesce(sum(witnessed AND different_positions),0) different
        FROM forward_check WHERE day>'2026-12-11'""")[0]
    out['cautions']=query("""SELECT
        (SELECT count(*) FROM issues) invalid,
        (SELECT count(*) FROM (SELECT symbol,t,provider FROM quotes
            GROUP BY symbol,t,provider HAVING count(DISTINCT printf('%.6f/%.6f/%.6f/%.6f/%d',o,h,l,c,shares))>1)) revisions,
        (SELECT count(*) FROM (SELECT account,day FROM paper GROUP BY account,day HAVING count(*)>1)) changed_ledgers,
        (SELECT count(*) FROM failures) failed_requests""")[0]
    out['missing_series']=query("""SELECT distinct f.key FROM failures f WHERE NOT EXISTS
        (SELECT 1 FROM receipts r WHERE r.key=f.key)""")
    return out


def main():
    now=datetime.now(CN).isoformat()
    if not list(RAW.glob('*.json')):
        raise FileNotFoundError('Collect data first')
    with closing(sqlite3.connect(DB)) as db:
        with db:
            db.executescript('BEGIN IMMEDIATE;\n'+Path(__file__).with_name('audit_schema.sql').read_text('utf8'))
            for i,(s,family) in enumerate(zip(START,FAMILY,strict=True)):
                db.execute('INSERT OR IGNORE INTO instruments VALUES(?,?,?)',
                           (s,family,'core' if i<5 else 'cash' if i==5 else 'control'))
            ingest(db)
            local_events(db,now)
            paper(db,datetime.now(CN).isoformat())
            report=summary(db)
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                raise ValueError('database integrity')
        text=json.dumps(report,ensure_ascii=False,indent=2)
        tmp=DB.with_suffix('.tmp')
        tmp.write_text(text,encoding='utf8')
        tmp.replace(DB.with_suffix('.json'))
        print(text)


if __name__=='__main__':
    main()
