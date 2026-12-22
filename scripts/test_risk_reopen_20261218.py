"""Offline checks for the R04 settlement adjustments and dependence diagnostic."""
from datetime import date, timedelta
import math
import unittest

from risk_reopen_20261218 import adjust, concentration


class TestReopen(unittest.TestCase):
    def setUp(self):
        self.original = ['2026-11-03', [3.,2.], [3.,1.99], [100,40000]]
        self.ev = dict(high=2.05, low=1.9, close=1.97, valid_hour=True,
                       shares=10000, secondary='', slot='match_multi')

    def apply(self, mode, qty=100, excluded=(), **kw):
        execution = self.original.copy()
        plan = {k:[0,qty] for k in ('A','B','shadow')}
        adjust(execution, plan, {**self.ev,**kw}, mode, excluded)
        self.assertEqual(self.original[1], [3.,2.])
        self.assertEqual(self.original[3], [100,40000])
        self.assertEqual(execution[2], self.original[2])
        return execution

    def test_direction_and_delay(self):
        self.assertEqual(self.apply('adverse')[1], [3.,2.05])
        self.assertEqual(self.apply('adverse',-100)[1], [3.,1.9])
        self.assertEqual(self.apply('delayed')[1], [3.,1.97])
        self.assertEqual(self.apply('delayed',0), self.original)

    def test_evidence_and_capacity(self):
        for mode in ('delayed','confirmed','adverse'):
            for kw in [dict(shares=9999),dict(secondary='ref'),dict(valid_hour=False)]:
                self.assertEqual(self.apply(mode,**kw)[3], [100,0])
            self.assertEqual(self.apply(mode)[3], [100,40000])
        self.assertEqual(self.apply('confirmed'), self.original)
        for slot in ('missing','conflict'):
            self.assertEqual(self.apply('confirmed',slot=slot)[3], [100,0])

    def test_block_does_not_leak(self):
        self.assertEqual(self.apply('open',excluded={self.original[0]})[3], [100,0])
        self.assertEqual(self.apply('reject')[3], [100,0])
        self.assertEqual(self.apply('open',excluded={'2026-11-04'}), self.original)

    def test_neutralization_keeps_horizon(self):
        start = date(2024,1,1)
        rows = [dict(day=str(start+timedelta(days=i)), log_gap=.01 if i in (50,51) else -.001)
                for i in range(150)]
        result = concentration(rows,2,.10)
        window = result['windows']['63']
        self.assertAlmostEqual(window['residual'],1.1*math.expm1(-.087/2))
        self.assertEqual(result['windows']['1']['start'],rows[50]['day'])
        self.assertEqual(result['months']['1']['months'],['2024-02'])
        self.assertEqual(result['month_count'],5)
        self.assertEqual(result['positive_months'],0)
