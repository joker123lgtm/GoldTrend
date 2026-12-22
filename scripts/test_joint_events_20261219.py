"""V7.0 J01, 20261219. Synthetic event windows only."""
from copy import deepcopy
import unittest

from joint_events_20261219 import GOLD, NAS, SYMBOLS, audit


class JointEvents(unittest.TestCase):
    def setUp(self):
        self.days = [f'2024-01-{x:02d}' for x in (2,3,4,5,8,9,10,11,12,15,16)]
        self.anchor = self.days[0]
        self.prices = {s:{d:(p,p,20000) for d in self.days}
                       for s,p in zip(SYMBOLS,(10.,20.,5.))}
        self.ex = {}
        self.data = self.prices,self.ex,{}
        self.daily = [dict(day=d,A_nav=100000.,A_cash=100000.,A_due=0.,
                           **{'A_q_'+s:0 for s in SYMBOLS}) for d in self.days[1:]]
        self.tables = dict(daily=self.daily)

    def run_events(self,*indices):
        return audit(self.data,self.tables,[self.days[i] for i in indices],self.anchor)

    def test_pretrade_nav_dividends_and_prices(self):
        signal, first, end = self.daily[0], self.days[2], self.days[6]
        signal.update(A_cash=96480.,A_due=20.,A_q_518880=100,A_q_513100=100,A_q_510880=100)
        self.prices[GOLD][first] = 9.,9.,999
        self.prices[NAS][first] = 20.4,20.4,999
        self.prices['510880'][first] = 4.8,4.8,999
        self.ex[first] = {'510880':dict(amount=.2,pay=self.days[3])}
        self.daily[1].update(A_div=20.,A_fee=5.,A_nav=99935.)
        self.daily[2]['A_nav'] = 99500.
        self.daily[5]['A_nav'] = 100600.
        self.prices[GOLD][end] = 9.,9.9,999
        self.prices[NAS][end] = 19.,19.38,999
        before = deepcopy((self.data,self.tables))
        (r,),skipped = self.run_events(1)
        self.assertFalse(skipped)
        self.assertEqual((self.data,self.tables),before)
        self.assertEqual((r['day'],r['open_day'],r['end']),(self.days[1],first,end))
        self.assertTrue(r['both'])
        self.assertAlmostEqual(r['open_nav'],99940.)
        self.assertAlmostEqual(r['gap'],-.0006)
        self.assertAlmostEqual(r['gap_gold'],-.001)
        self.assertAlmostEqual(r['gap_nas'],.0004)
        self.assertAlmostEqual(r['gap_other'],0.)
        self.assertAlmostEqual(r['post'],100600/99940-1)
        self.assertAlmostEqual(r['worst'],99500/99940-1)
        self.assertAlmostEqual(r['gold'],.1)
        self.assertAlmostEqual(r['nas'],-.05)
        self.assertAlmostEqual((1+r['gap'])*(1+r['post']),r['end_nav']/r['close_nav'])

    def test_anchor_and_consecutive_windows_skip_unheld_quotes(self):
        self.daily[3]['A_nav'] += 1
        rows,skipped = self.run_events(0,5)
        self.assertFalse(skipped)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['end'],rows[1]['day'])
        self.assertEqual(rows[0]['worst'],0.)
        self.assertFalse(rows[0]['both'])

    def test_incomplete_and_overlap(self):
        self.assertEqual(self.run_events(6),([],[dict(day=self.days[6],reason='incomplete')]))
        for indices in ((0,4),(1,1),(5,0)):
            with self.assertRaises(ValueError):
                self.run_events(*indices)

    def test_missing_held_quote_and_missing_main_quote(self):
        self.daily[0]['A_q_511260'] = 100
        rows,skipped = self.run_events(1)
        self.assertFalse(rows)
        self.assertIn('511260',skipped[0]['reason'])
        self.daily[0]['A_q_511260'] = 0
        del self.prices[NAS][self.days[4]]
        self.assertIn(NAS,self.run_events(1)[1][0]['reason'])

    def test_split_precedes_quote_exclusion(self):
        for i,row in enumerate(self.daily):
            row['day'] = f'2022-01-{i+9:02d}'
        rows,skipped = audit(self.data,self.tables,['2022-01-09'],'2022-01-08')
        self.assertFalse(rows)
        self.assertEqual(skipped,[dict(day='2022-01-09',reason='split')])

    def test_ledger_missing_day_is_not_a_shorter_window(self):
        del self.daily[3]
        with self.assertRaises(ValueError):
            self.run_events(0)
