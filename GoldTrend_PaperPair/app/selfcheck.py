"""Self-test runs against temporary synthetic data. No access to the live paper database."""
import json,sqlite3,tempfile,hashlib
from datetime import datetime
from pathlib import Path
from contextlib import closing
from runner import run,history,HERE,load
from model import planned,initial,settle,check
from feeds import CN,corporate,prices
from cash_rule import plan_cash

seed=load(HERE/'seed.json')
def when(d,hm='18:45'):return datetime.fromisoformat('2026-12-'+d+'T'+hm+':00+08:00')
def fake(hist,dates,fetch):
    c=hist[-1][2]
    return [[d,c,c,[10000000]*6] for d in dates],{},{},{'policy':'test'}
def save(root,old,d,hm='18:45',adapter=fake):return run(root,when(d,hm),adapter,old)
def getrows(root):
    with closing(sqlite3.connect(root/'paper_pair.sqlite')) as db:return history(db)
def test():
    with tempfile.TemporaryDirectory() as tmp:
        top=Path(tmp);root=top/'pair';old=top/'old.sqlite'
        with closing(sqlite3.connect(old)) as db:
            db.executescript("CREATE TABLE ledger(date TEXT,equity REAL);INSERT INTO ledger VALUES ('2026-12-11',120000),('2026-12-14',121200); CREATE TABLE config(key TEXT,value TEXT);");db.commit()
        before=hashlib.sha256(old.read_bytes()).hexdigest()
        first=save(root,old,'13')
        assert first['V58']==first['V64B']==100000 and first['records']==0
        p=getrows(root)[0]['plan']
        assert p['A']==p['B']==[0,8300,0,0,0,0] and p['signal']['weak']
        assert save(root,old,'14','09:55')['records']==0
        r=save(root,old,'14');assert r['processed']==1 and r['mode']=='ON_TIME'
        assert save(root,old,'14')['processed']==0
        assert getrows(root)[-1]['state']['A']['q']==[0,8300,0,0,0,0]
        assert '101000.0' in (root/'comparison.csv').read_text(encoding='utf-8-sig')
        r=save(root,old,'17');assert r['processed']==3 and r['mode']=='BACKFILL'
        assert getrows(root)[2]['mode']=='LATE_SETTLE'
        for fault in ['gap','error']:
            def broken(hist,dates,fetch):
                if fault=='gap':return [],{},{},{}
                raise ValueError('行情异常')
            try: save(root,old,'18',adapter=broken)
            except ValueError:pass
            else:raise AssertionError('错误未被阻断')
            assert len(getrows(root))==5
        assert before==hashlib.sha256(old.read_bytes()).hexdigest()
        new=top/'daytime'
        save(new,old,'14','10:00');save(new,old,'14')
        assert getrows(new)[-1]['mode']=='START_WAIT' and getrows(new)[-1]['state']['B']['cash']==100000
        late=save(top/'later',old,'17')
        assert late['anchor']=='2026-12-17' and late['records']==0 and late['V58']==100000
        p=planned(seed['bars'],initial(),seed['changes'],True)
        assert p['B'][:5]==p['A'][:5]
        def short(free,held,slot,ex=False):
            return plan_cash(free=free,prior_nav=100000,held=held,pending_exit=ex,slot=slot,limit=125,capacity=10000,commission=.00015,slippage=.0002)[0]
        assert short(30000,0,True)==100 and short(27000,0,True)==0 and short(30000,0,False)==0
        assert short(4999,100,False)==-100 and short(5000,100,False)==0 and short(10000,100,False,True)==-100
        st=initial();hist=seed['bars'];p=planned(hist,st,seed['changes'],False)
        op=hist[-1][2][:];op[1]=p['up'][1]
        settle(st,p,['2026-12-14',op,op,[10**7]*6])
        assert st['A']['q'][1]==0 and st['A']['cash']==100000
        # Dividend is accrued before ex-day trading but paid only on the pay date.
        st=initial()
        for k in 'AB':st[k].update(q=[0,0,100,0,0,0],cash=99658.8)
        e={'510880':dict(pay='2026-12-16',amount=.1)}
        p=planned(hist,st,seed['changes'],False,e)
        bar=['2026-12-14',hist[-1][1],hist[-1][2],hist[-1][3]]
        settle(st,p,bar)
        assert st['B']['due']==[['2026-12-16',10.0]] and st['B']['paid']==0
        p=planned(hist+[bar],st,seed['changes'],False)
        settle(st,p,['2026-12-16']+bar[1:])
        assert st['B']['paid']==10 and st['B']['due']==[]
        assert corporate('511260 除息日 折算日<tr><td>2026年</td><td>2026-12-22</td><td>2026-12-23</td><td>每10份派现金10.50元</td><td>2026-12-25</td></tr>','511260')['2026-12-23']['amount']==1.05
        print('Self-test OK. No operational account was used.')
if __name__=='__main__':
    check(__debug__,'不可使用 -O 模式')
    test()
