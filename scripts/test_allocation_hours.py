"""V7.0 A02, 20261215. Synthetic checks for hourly data quality gates."""
import unittest

import allocation_hours as a


class HourTests(unittest.TestCase):
    def setUp(self):
        self.daily = {'sina':[2,2.2,1.9,2.1,4000],'tencent':[2,2.2,1.9,2.1,4000]}
        self.hours = [(slot,[2,2.2,1.9,2.1,1000]) for slot in a.SLOTS]
        self.hours[0][1][3] = 2.05

    def obs(self,day='2026-07-06',halts=None):
        return a.assess('513100',day,self.daily,self.hours,halts or set())

    def test_time_and_halt(self):
        self.assertEqual(self.obs()['delayed'],2.05)
        self.assertIsNone(self.obs(halts={'2026-07-06'})['delayed'])
        self.hours.pop(0)
        self.assertIn('no_1030',self.obs()['issues'])
        self.assertFalse(self.obs()['usable'])
        self.hours.clear()
        self.assertIsNone(self.obs()['delayed'])

    def test_regime_never_relaxes_conflict(self):
        self.hours[-1][1][3] = 2.099
        for day,regime in [('2026-07-03','SH_before'),('2026-07-06','SH_after')]:
            x = self.obs(day)
            self.assertEqual(x['regime'],regime)
            self.assertEqual(x['issues'],'close_conflict')
            self.assertFalse(x['usable'])
        self.assertEqual(a.close_regime('159985','2026-07-06'),'SZ')

    def test_inconsistent_daily_or_volume(self):
        self.daily['tencent'][3] = 2.09
        self.assertIn('daily_conflict',self.obs()['issues'])
        self.daily.pop('tencent')
        self.hours[1][1][-1] = 0
        x = self.obs()
        self.assertIn('single_or_missing',x['issues'])
        self.assertIn('invalid_or_zero',x['issues'])
        self.assertIsNone(x['delayed'])
        self.hours[1][1][-1] = 3000
        self.assertIn('excess_volume',self.obs()['issues'])

    def test_missing_bar_never_becomes_usable(self):
        self.hours[1] = ('11:30:00',None)
        self.assertFalse(self.obs()['usable'])
        self.assertIsNone(self.obs()['delayed'])
