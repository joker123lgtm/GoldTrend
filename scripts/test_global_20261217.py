"""GoldTrend V7.0 G01, 20261217. Offline checks only."""
import unittest

import collect_us_real_20261217 as yields
import global_context_20261217 as context
import global_replay_20261217 as g
import replay_attribution as r


class GlobalTests(unittest.TestCase):
    def test_private_start(self):
        local = g.replay_module()
        self.assertEqual(local.ANCHOR,'2021-12-10')
        self.assertEqual(r.ANCHOR,'2017-12-29')
        self.assertIsNot(local,r)

    def test_leave_out_and_dates(self):
        days = ['2021-12-10','2022-12-09','2023-12-11','2024-12-11','2025-12-11','2026-12-11']
        result = g.slices(days,[100,100,110,110,110,110])
        self.assertEqual(len(result),5)
        self.assertAlmostEqual(result['2023-12-11']['without'],0)
        self.assertAlmostEqual(result['2022-12-09']['without'],1.1**(r.YEAR/r.elapsed(days[1],days[-1]))-1)
        with self.assertRaises(ValueError):
            g.slices(days[:2]+days[1:], [100]*7)

    def test_effects_cluster(self):
        days = ['2022-03-17','2022-03-18','2022-04-14','2022-04-15','2022-04-18']
        changes = {'2022-03-17':25}
        baseline = [dict(day=d,weak=i!=2,bp=25,gold=.4,nas=.4 if i!=2 else .8)
                    for i,d in enumerate(days[:-1])]
        other = [dict(x,bp=0,nas=.8) for x in baseline]
        res = g.effects(baseline,other,days,changes)
        self.assertEqual([d['sessions'] for d in res],[2,1])
        self.assertEqual(len(set(d['cycle_start'] for d in res)),1)
        self.assertEqual(res[0]['first_execution'],days[1])
        other[1]['gold'] = 0.
        with self.assertRaises(ValueError):
            g.effects(baseline,other,days,changes)

    def test_asof_excludes_future(self):
        x = {'2024-02-02':3,'2024-02-05':0}
        self.assertEqual(context.point(x,'2024-02-04'),('2024-02-02',3))
        with self.assertRaises(ValueError):
            context.point(x,'2024-02-15')

    def test_treasury_dates_and_no_interpolation(self):
        data = b'Date,10 YR\n12/08/2026,2.00\n12/09/2026,N/A\n12/10/2026,2.01\n12/14/2026,2.03\n'
        self.assertEqual(yields.parse(data,'csv',2026),{'2026-12-08':'2.00','2026-12-10':'2.01'})
        with self.assertRaises(ValueError):
            yields.parse(data+b'12/10/2026,2.02\n','csv',2026)

    def test_stress_is_required(self):
        good = dict(cagr=.004,mdd=-.004,max_underwater=3,vol=.002,
                    ret={i:.004 for i in range(5)},without={i:.004 for i in range(5)})
        diff = {s:{'B-F':good.copy()} for s in g.p.SCENARIOS}
        ci = {'63':{'B-F':[.001,.01]}}
        self.assertTrue(g.verdict('B-F',diff,ci,2)['passed'])
        diff['halt']['B-F']['cagr'] = -.0001
        self.assertFalse(g.verdict('B-F',diff,ci,2)['passed'])
