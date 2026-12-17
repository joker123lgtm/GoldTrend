"""Synthetic acceptance checks. Does not touch account or research files."""
import json
from pathlib import Path
import sqlite3
import unittest
from audit_store import parse_quotes


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.executescript(Path(__file__).with_name('audit_schema.sql').read_text('utf8'))
        self.addCleanup(self.db.close)

    def test_prices_and_cutoff(self):
        data = {'data':{'sh518880':{'day':[
            ['2026-12-10',2,3,4,1,4], ['2026-12-11',2,9,4,1,3],
            ['2026-12-14',2,2,4,1,4]]}}}
        rows=list(parse_quotes('tencent_518880_2026',json.dumps(data),'2026-12-11'))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0][1][3:],(2,4,1,3,400))
        self.assertIsNone(rows[1][1])
        data['data']['sh518880']['day']*=2
        with self.assertRaises(ValueError):
            list(parse_quotes('tencent_518880_2026',json.dumps(data),'2026-12-11'))

    def test_no_sample_inflation(self):
        for provider,price,version in [('sina',2,'1'),('tencent',2,'1'),('sina',2.01,'2')]:
            self.db.execute("INSERT INTO quotes VALUES('518880','2026-12-10',?,2,3,1,?,400,?,?)",
                            (provider,price,version,version))
        self.assertEqual(self.db.execute('SELECT sources,price_check,matched_close FROM daily').fetchall(),
                         [(2,'conflict',None)])

    def test_witness(self):
        plan={'A':[1],'B':[1]}
        day='2026-12-15'
        for dt,mode,raw in [('2026-12-14','START',dict(plan=plan,nextday=day)),
                            (day,'ON_TIME',dict(used=plan,state={'A':{'deals':[['513100',100,100,2,5]]}}))]:
            stamp=dt+'T19:00:00+08:00'
            self.db.execute("INSERT INTO paper VALUES('PAIR',?,?,?,?,?,?)",
                            (dt,mode,stamp,stamp,'1',json.dumps(raw)))
        def witnessed():
            return self.db.execute('SELECT witnessed FROM forward_check WHERE day=?',(day,)).fetchone()[0]
        self.assertEqual(witnessed(),1)
        self.assertEqual(self.db.execute('SELECT status FROM fills_check').fetchone()[0],'missing_opening_evidence')
        self.db.execute("UPDATE paper SET mode='BACKFILL' WHERE day=?",(day,))
        self.assertEqual(witnessed(),0)
        self.db.execute("UPDATE paper SET mode='ON_TIME',first_seen='2026-12-15T09:15:00+08:00'")
        self.assertEqual(witnessed(),0)

    def test_cluster(self):
        for day,detail in [('01','["25","0"]'),('02','["25","0"]'),('03','["0","25"]')]:
            for h in ['1','2']:
                self.db.execute("INSERT INTO events VALUES('USD',?,'fed_table',?,'fed',?,'now')",
                                ('2026-01-'+day,detail,h))
        self.assertEqual(self.db.execute('SELECT count(*),count(distinct episode) FROM fed_cycles').fetchone(),(3,2))

    def quote(self,day,slot=None,price=2.0,shares=400,provider='tencent',snapshot='a'):
        stamp='2026-12-'+day
        if slot:
            stamp+=' '+slot+':00'
            provider='minutes'
        self.db.execute("INSERT INTO quotes VALUES('513100',?,?,?,3,1,2,?,?,?)",
                        (stamp,provider,price,shares,snapshot,snapshot))

    def v50(self,day,version='a'):
        self.db.execute("INSERT INTO paper VALUES('V50',?,'DAY_END','now','now',?,?)",
                        ('2026-12-'+day,version,json.dumps(dict(quantity=100,opening=2))))

    def pair(self,day,quantity=100,price=2.0):
        deal=['513100',100,quantity,price,5]
        self.db.execute("INSERT INTO paper VALUES('PAIR',?,'ON_TIME','now','now','a',?)",
                        ('2026-12-'+day,json.dumps({'state':{'A':{'deals':[deal]}}})))

    def test_opening_coverage(self):
        for day in ('01','02','03','04','07','08','09'):
            self.quote(day)
        self.quote('01','10:00',price=2.1)
        self.quote('02','09:35')
        self.quote('02','09:40',price=2.5,shares=800)
        self.quote('04','10:35')
        self.quote('07','10:35')
        self.db.execute("INSERT INTO events VALUES('513100','2026-12-07','halt','10:30','sse','a','now')")
        self.quote('08','09:35',price=2.001)
        self.quote('09','09:35')
        self.quote('09',price=2.002,provider='sina')
        self.quote('10','09:35')
        self.assertEqual(self.db.execute("""SELECT status,price_match,first_volume FROM opening_coverage
                                            ORDER BY day""").fetchall(),[
            ('window_start_uncertain',None,400),('proxy_only',1,400),('missing_minutes',None,None),
            ('late_open_review',1,400),('halt_review',1,400),('opening_price_gap',0,400),
            ('daily_conflict',None,400),('missing_daily',None,400)])
        # A second download's truncated first day should also remain uncertain.
        self.quote('11')
        self.quote('11','11:00',snapshot='b')
        self.assertEqual(self.db.execute("SELECT window_start FROM opening_coverage WHERE day='2026-12-11'").fetchone(),(1,))

    def test_fill_diagnostics(self):
        for day in ('01','02','03','04','07'):
            self.quote(day)
        self.quote('01','09:35')
        self.quote('02','09:35',shares=50)
        self.quote('03','09:35',shares=0)
        self.quote('04','10:35',shares=50)
        self.quote('07','09:35')
        for day in ('01','02','03','04'):
            self.pair(day)
        self.pair('07',price=2.001)
        self.assertEqual(self.db.execute("""SELECT status,fill_price_match,volume_exceeded
                                             FROM fills_check ORDER BY day""").fetchall(),[
            ('proxy_only',1,0),('volume_exceeded',1,1),('no_first_volume',None,None),
            ('late_open_review',1,1),('opening_price_gap',0,0)])

    def test_ledger_quarantine(self):
        self.v50('01')
        self.v50('01','b')
        self.v50('02')
        self.pair('02')
        self.assertEqual(self.db.execute("SELECT versions FROM ledger_days WHERE versions>1").fetchall(),[(2,)])
        self.assertEqual(self.db.execute("SELECT account,status FROM fills_check ORDER BY account").fetchall(),
                         [('A','missing_opening_evidence'),('V50','prior_ledger_conflict')])

if __name__=='__main__':
    unittest.main()
