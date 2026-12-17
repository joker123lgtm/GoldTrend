"""Synthetic checks for V7.0 allocation and reporting, 20261215."""
from copy import deepcopy
from math import sqrt
from statistics import stdev
import unittest

import allocation_replay as a
import allocation_report as b
import replay_attribution as r


class AllocationTests(unittest.TestCase):
    def test_balance_and_caps(self):
        for held,expected in ((200,400),(1200,0)):
            shadow = [dict(cash=800,q=held),dict(cash=200,q=0)]
            self.assertEqual(a.balance(shadow,[1,1]),expected-800)
            self.assertEqual(shadow,[dict(cash=expected,q=held),dict(cash=1000-expected,q=0)])
            self.assertEqual(a.balance(shadow,[1,1]),0)
        shadow.reverse()
        a.balance(shadow,[1,1])
        self.assertEqual(shadow[0]['cash'],1000)

    def test_match_and_clip(self):
        for rho in (-.5,0,.5):
            ref = dict(target_risk=.04,wg=.1,wn=.2)
            sig = (.1,.2)
            t,budget,scale = a.allocation('E',(.5,.5),sig,rho,None,ref)
            self.assertAlmostEqual(t[0],2*t[1])
            self.assertAlmostEqual(a.risk([x/2 for x in t],sig,rho),.04)
            self.assertEqual(scale,1)
            t,budget,scale = a.allocation('E',(.01,.5),sig,rho,None,ref)
            self.assertAlmostEqual(t[0],1)
            self.assertAlmostEqual(t[1],.01)
            self.assertLess(scale,1)
            self.assertAlmostEqual(a.risk([.01,.005],sig,rho),budget*scale)

    def test_direction_and_simple(self):
        ref = dict(target_risk=.03,wg=.1,wn=.2)
        t,budget,scale = a.allocation('H',(.5,.5),(.5,.5),0,None,ref)
        self.assertAlmostEqual(2*t[0],t[1])
        self.assertAlmostEqual(budget,a.FIXED)
        for rule in 'DSBK':
            t,_,_ = a.allocation(rule,(.5,.5),(.5,.5),0,(.2,.7))
            if rule=='K':
                self.assertEqual(t[0],t[1])
            else:
                self.assertEqual(t,(.5,.5) if rule=='S' else (.2,.7))
        with self.assertRaises(ValueError):
            a.allocation('E',(.5,.5),(.5,.5),0,None)

    def test_previous_week_only(self):
        hist = [[str(i),[],[10+i%5,20+i%7]] for i in range(63)]
        sigma = []
        for j in (0,1):
            px = [row[2][j] for row in hist[:61]]
            sigma.append(stdev(q/p-1 for p,q in zip(px,px[1:]))*sqrt(252))
        sig = dict(vol_date='60',sigma=sigma)
        before = a.dependence(hist,sig)
        hist[-2][2] = [1,1]
        hist[-1][2] = [100000,0]
        self.assertEqual(a.dependence(hist,sig),before)

    def test_log_link_flat_day_and_costs(self):
        rows = []
        for day,nav,pnl in [('1',100000,0),('2',110000,10000),('3',100000,-10000)]:
            row = {'day':day,'A_nav':nav,'A_fee':5}
            row.update({'A_pnl_'+s:0 for s in r.SYMBOLS})
            row['A_pnl_518880'] = pnl
            rows.append(row)
        orders = [dict(day=d,symbol='518880',cost=5) for d in '123']
        linked = b.attribution(rows,orders,1)
        self.assertAlmostEqual(linked['518880'],-linked['expenses'])
        self.assertLess(linked['expenses'],0)
        self.assertAlmostEqual(sum(b.attribution(rows[:2],orders[:2],2).values()),sqrt(1.1)-1)

    def test_monthly_and_attribution(self):
        dates = ['2025-11-28','2025-12-31','2026-01-30','2026-02-02']
        out = b.rolling(dates,[100,110,99,2],1)
        self.assertEqual(out['n'],2)
        self.assertAlmostEqual(out['worst'],-.1)
        dec = b.decompose({k:dict(cagr=v) for k,v in zip('BEHK',[.14,.13,.11,.09])})
        self.assertAlmostEqual(dec['level'],.035)
        self.assertAlmostEqual(dec['tilt'],.015)

    def test_reject_one_bad_year(self):
        d = dict(cagr=.003,vol=0,mdd=0,max_underwater=0,segments={'a':1,'b':1},
                 without={'y1':.01,'y2':-.0001})
        results = {'both':{'D':dict(cagr=.14),'B':dict(cagr=.12)}}
        out = b.gates('D',results,{'D-B':d,'D-S':deepcopy(d)},{'63':{'D-B':[.001,.01]}})
        self.assertTrue(out['statistical'])
        self.assertFalse(out['economic'])
        self.assertFalse(out['checks']['without'])
