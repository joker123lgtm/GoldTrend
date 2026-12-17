"""N01 causality, unit and veto checks. Does not touch operational data."""
import unittest
from copy import deepcopy
from decimal import Decimal
import premium_study as p


class Timing(unittest.TestCase):
    def setUp(self):
        self.days = ['2022-01-'+s for s in '05 06 07 10 11 12 13 14 17 18 19 20 21 24'.split()]
        self.prices = {d:(1, 5.25 if d<'2022-01-13' else 1.01,100) for d in self.days
                       if d!='2022-01-13'}
        self.nav = {d:Decimal('5' if d<'2022-01-13' else '1') for d in self.days}

    def flags(self, i, notices=(), **kw):
        return p.flags(self.days,self.prices,self.nav,notices,i,**kw)

    def test_three_session_lag_crossing_split(self):
        f=self.flags(8)
        self.assertEqual((f['ref'], f['P'], f['age']), ('2022-01-12',True,3))
        self.assertEqual((self.flags(9)['ref'], self.flags(9)['age']), ('2022-01-12',4))
        self.assertFalse(self.flags(10)['P'])
        self.assertTrue(self.flags(10,lag=5)['P'])
        self.assertEqual(f['deviation'], .05)

    def test_cannot_use_just_published_nav_or_same_day_notice(self):
        f=self.flags(8)
        for d in self.days[6:]:
            self.prices[d] = (1, 55, 500)
            self.nav[d] = Decimal('100')
        self.assertEqual(f,self.flags(8,['2022-01-17','2022-01-18']))

    def test_weekend_and_delay(self):
        notices=['2022-01-14','2022-01-15','2022-01-16']
        self.assertEqual(self.flags(8,notices)['notice'],'2022-01-16')
        self.assertFalse(self.flags(9,notices)['W'])
        self.assertTrue(self.flags(9,notices,delay=1)['W'])
        self.assertFalse(self.flags(7,notices)['W'])

    def test_stale_ignored(self):
        self.nav={self.days[2]:Decimal('1')}
        self.assertTrue(self.flags(9)['P'])
        self.assertIsNone(self.flags(10)['ref'])
        self.assertFalse(self.flags(10)['P'])


class Screen(unittest.TestCase):
    def test_positive_buy_only_after_planning(self):
        info=dict(signal='2024-01-31',P=True,P_episode='2024-01-30',trade_day='2024-02-01')
        for want in (200,-300,0):
            plan=dict(A=[100,want,300,400,0,0],B=[100,want,300,400,0,100],shadow=[100,want],
                      source=info['signal'], up=[1,2],limit=[1,2])
            skipped=[]
            expected=deepcopy(plan)
            if want>0:
                expected['A'][1]=expected['B'][1]=0
            p.intercept(plan, 'P', info, skipped)
            self.assertEqual(plan,expected)
            self.assertEqual(len(skipped),int(want>0))

    def test_sequential_days_not_independent(self):
        self.assertEqual(p.spells([True,True,False,False,True]),2)
        self.assertEqual(p.spells([False]*10),0)

    def test_small_and_unstable_gain_rejected(self):
        delta=dict(cagr=.0019, mdd=-.0051, max_underwater=31,segments={'1':1,'2':0,'3':-1})
        cases={k:{'P':{'delta':dict(delta)},'W':{'delta':dict(delta)}} for k in p.SCENARIOS}
        cases['halt']['P']['delta']['cagr']=0
        self.assertFalse(any(p.gates(cases,{'63':{'P':[-1,1]}},'P').values()))


@unittest.skipUnless(all(f.is_file() for f in p.PINS) and (p.r.APP/'model.py').is_file()
                     and (p.r.STORE/'goldtrend.sqlite').is_file(), 'N01 frozen inputs local only')
class LocalPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data,cls.nav,cls.ann,cls.halts,_,_ = p.evidence()
        cls.signals=p.schedule(cls.data,cls.nav,cls.ann)

    def test_future_announcements_and_nav_immaterial(self):
        last='2026-03-24'
        prior_nav={d:v for d,v in self.nav.items() if d<last}
        prior_notices=[d for d in self.ann if d<last]
        truncated=p.schedule(self.data,prior_nav,prior_notices)
        self.assertTrue(all(truncated[d]==v for d,v in self.signals.items() if d<=last))
        self.assertEqual(len(self.signals),2170)
        for signal,v in self.signals.items():
            self.assertLess(signal,v['trade_day'])
            self.assertLess(v['notice'] or '',signal)
            self.assertTrue(3 <= v['age'] <= 7)

    def test_reference_and_first_divergence(self):
        base,trades,_=p.simulation(self.data,self.signals,'base','normal',self.halts)
        p.match_previous(base,trades,'normal')
        for rule in 'WP':
            daily,orders,veto=p.simulation(self.data,self.signals,rule,'normal',self.halts)
            skipped={x['day'] for x in veto}
            first=next(i for i,r in enumerate(daily) if r['day'] in skipped)
            self.assertEqual(daily[:first],base[:first])
            self.assertNotEqual(daily[first]['A_q_513100'],base[first]['A_q_513100'])
            self.assertFalse(any(t['symbol']=='513100' and t['requested']>0 and t['day'] in skipped
                                 for t in orders))
            self.assertAlmostEqual(p.r.metrics(daily,orders,'A')['ending'],daily[-1]['A_nav'])


if __name__=='__main__':
    unittest.main()
