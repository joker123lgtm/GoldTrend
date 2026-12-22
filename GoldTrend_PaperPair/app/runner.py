"""Two paper accounts. One atomic session per date. No broker API."""
import sys,json,sqlite3,os,tempfile,logging,hashlib
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import date
from contextlib import closing
from model import initial,planned,settle,check,S,targets
import feeds
from feeds import DAY,ASOF,now
import report

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
DATA=ROOT/'data'
V50=ROOT.parent/'GoldTrend'/'paper.sqlite'
def fmt(obj):
    return json.dumps(obj,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def load(f):return json.loads(f.read_text(encoding='utf-8-sig'))
def put(f,text,encoding='utf-8'):
    f.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile('w',encoding=encoding,newline='',dir=f.parent,delete=False) as t:
        t.write(text)
    try:os.replace(t.name,f)
    finally:Path(t.name).unlink(missing_ok=True)
def calendar(last,today,fetch,root):
    cal=[]
    for year in range(int(last[:4]),today.year+1):
        p=(HERE if year==2026 else root/'calendar')/(str(year)+'.json')
        if not p.exists():
            y=feeds.sessions(fetch('sse.html',feeds.SSE),year)
            put(p,fmt(y))
        cal.extend(load(p))
    check(last in cal,'上一交易日与日历不符')
    return cal
def monthly(day,cal):
    i=cal.index(day)+1
    return i==len(cal) or cal[i][:7]!=day[:7]
def stages(root,clock,db,fetch,adapter=feeds.refresh,live=False):
    db.execute('BEGIN IMMEDIATE')
    db.execute('CREATE TABLE IF NOT EXISTS sessions (day TEXT PRIMARY KEY, payload TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS cache (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)')
    old=db.execute('SELECT payload FROM cache WHERE id=1').fetchone()
    last=db.execute('SELECT day,payload FROM sessions ORDER BY day DESC LIMIT 1').fetchone()
    check(bool(old)==bool(last),'账本与缓存状态不一致')
    if old:
        c=json.loads(old[0]);prev=json.loads(last[1]);st=prev['state']
        check(last[0]==c['bars'][-1][0],'账本日期冲突')
    else:
        c=load(HERE/'seed.json');st=initial();prev=None
    hist=c['bars'];start=hist[-1][0]
    today=clock.date();day=today.isoformat();hm=clock.strftime('%H:%M')
    cal=calendar(start,today,fetch,root)
    cutoff=day if hm>='15:30' else (today-DAY).isoformat()
    check(cutoff>=start,'本机日期早于冻结数据或已入账日期')
    dates=[d for d in cal if start<d<=cutoff]
    check(len(dates)<=300,'待补日超过 300 个交易日，需要逐段核对')
    if not dates and old:
        db.commit()
        return 0,'已是最近完成交易日'
    rates=c['changes'];events=c.get('events',{})
    evidence={'policy':'frozen','quotes':{s:'frozen' for s in S}}
    if dates:
        bars,changes,actions,evidence=adapter(hist,dates,fetch)
        check([x[0] for x in bars]==dates,'缺少交易日，整批撤销')
        for k,b in changes.items():
            if k>start:rates[k]=b
            elif k>ASOF:check(rates.get(k,0)==b,'政策历史修订 '+k)
        for k,items in actions.items():
            if old and c['anchor']<k<=start:
                check(events.get(k)==items,'发现滞后或修订分红，需核查 '+k)
            events[k]=items
        if not old:
            hist.extend(bars)
    else:bars=[]
    if not old:
        c['anchor']=hist[-1][0]
        c['skip_first']=day in cal and '09:15'<=hm<'15:30'
        bars=[None]
    for bar in bars:
        used=None
        if bar is not None:
            d=bar[0];used=prev['plan']
            check(used['source']==hist[-1][0] and hist[-1][0]<d,'盘前计划失配')
            ex=events.get(d,{})
            if used['ex']!=ex:
                # No retroactive trades using revised information. Flag ex-date adjustments.
                oldplan=used
                used=planned(hist,st,rates,monthly(hist[-1][0],cal),ex)
                check(used['signal']==oldplan['signal'],'历史信号冲突')
                mode='EX_REPLAY'
            elif prev['time'][:10]<d or (prev['time'][:10]==d and prev['time'][11:16]<'09:15'):
                mode='ON_TIME' if day==d else 'LATE_SETTLE'
            else:mode='BACKFILL'
            if c.get('skip_first'):
                c['skip_first']=False
                used.update(A=[0]*6,B=[0]*6,shadow=[0,0],note='wait')
                mode='START_WAIT'
            st=settle(st,used,bar)
            hist.append(bar)
        else:
            d=hist[-1][0];mode='START'
        idx=cal.index(d)
        nextday=cal[idx+1] if idx+1<len(cal) else None
        turn=monthly(d,cal)
        plan=planned(hist,st,rates,turn,events.get(nextday,{}))
        if c.get('skip_first'):plan.update(A=[0]*6,B=[0]*6,shadow=[0,0],note='wait')
        prev=dict(day=d,mode=mode,time=(now() if live else clock).isoformat(),state=st,plan=plan,used=used,bar=hist[-1],
                  source=evidence,nextday=nextday)
        db.execute('INSERT INTO sessions VALUES (?,?)',(d,fmt(prev)))
    c.update(bars=hist[-340:],events=events)
    db.execute('INSERT OR REPLACE INTO cache VALUES(1,?)',(fmt(c),))
    db.commit()
    return (len(dates) if old else 0),('交易日已结算' if old else '两账户各 100,000 元，空仓起步。历史只用于预热。')
def history(db):
    return [json.loads(x[0]) for x in db.execute('SELECT payload FROM sessions ORDER BY day')]
def run(root=DATA,clock=None,adapter=feeds.refresh,v50=V50,mode='update'):
    root.mkdir(parents=True,exist_ok=True)
    live=clock is None
    clock=clock or now()
    archive=root/'sources'/clock.strftime('%Y%m%d-%H%M%S-%f')
    fetch=feeds.Fetch(archive)
    f=root/'paper_pair.sqlite'
    if not f.exists() and (root/'initialized').exists():
        raise RuntimeError('账本缺失，请从备份恢复，拒绝重置')
    if mode=='status':check(f.exists(),'尚未初始化')
    with closing(sqlite3.connect(f,timeout=540)) as db:
        try:
            if mode=='update':n,msg=stages(root,clock,db,fetch,adapter,live)
            else:n,msg=0,'只读刷新报表'
            rows=history(db)
            check(rows,'没有已结算快照')
            if not (root/'initialized').exists():put(root/'initialized',rows[0]['day'])
        except Exception:
            db.rollback()
            raise
        finally:
            if fetch.info:put(archive/'manifest.json',fmt(fetch.info))
    last=rows[-1]
    vinfo=report.write(root,rows,v50,put)
    info=dict(state='OK',time=clock.isoformat(),anchor=rows[0]['day'],latest=last['day'],processed=n,
              message=msg,V50=vinfo,V58=last['state']['A']['nav'],V64B=last['state']['B']['nav'],
              records=len(rows)-1,source=last['source'],mode=last['mode'])
    if mode=='update':put(root/'health.json',fmt(info))
    put(root/'next_plan.json',json.dumps(last['plan'],ensure_ascii=False,indent=2))
    return info
def main():
    DATA.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(handlers=[RotatingFileHandler(DATA/'daily.log',maxBytes=2000000,backupCount=3,encoding='utf-8')],
                        format='%(asctime)s %(levelname)s %(message)s',level=logging.INFO)
    mode=sys.argv[1] if len(sys.argv)>1 else 'update'
    try:
        check(mode in ('update','status'),'用法 runner.py update 或 status')
        info=run(mode=mode)
        logging.info(fmt(info));print(fmt(info))
    except Exception as e:
        info=dict(state='ERROR',time=now().isoformat(),message=str(e))
        if mode=='update':put(DATA/'health.json',fmt(info))
        logging.exception(str(e));print(fmt(info));return 1
    return 0
if __name__=='__main__':sys.exit(main())
