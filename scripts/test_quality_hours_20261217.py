"""Offline quality controls for GoldTrend V7.0 Q01, 20261217."""
import json
import unittest

import quality_hours_20261217 as q


class HourlyPrecision(unittest.TestCase):
    def test_tick_boundaries_and_units(self):
        self.assertEqual(q.ticks('2.166010'),2166)
        self.assertEqual(q.ticks('2.165990'),2166)
        for value in ('2.166011','2.165989','0','NaN','Infinity','-0.001'):
            with self.assertRaises(ValueError):
                q.ticks(value)
        self.assertEqual(q.bar([2.166,2.180,2.162,2.176,100]),(2166,2180,2162,2176,100))
        for invalid in ([2.,1.,1.,1.,100],[1.,2.,1.,2.,0],[1.,2.,1.,2.,1.5]):
            with self.assertRaises(ValueError):
                q.bar(invalid)

    def test_regime_and_session_boundaries(self):
        self.assertEqual(q.a.close_regime('518880','2026-07-03'),'SH_before')
        self.assertEqual(q.a.close_regime('518880','2026-07-06'),'SH_after')
        self.assertEqual(q.a.close_regime('159985','2026-07-06'),'SZ')
        self.assertEqual(q.expected_slots('14:00:00')[0],'13:05:00')
        self.assertEqual(q.expected_slots('11:30:00')[0],'10:35:00')

    def test_edge_and_gaps_never_count_as_corroboration(self):
        one = (2166,2170,2159,2167,10)
        all_bars = (2166,2170,2159,2167,120)
        hours = [('11:30:00',all_bars)]
        five = [(t,one) for t in q.expected_slots('11:30:00')]
        for subset,edge,status in (([],False,'missing'),(five,True,'truncated_first_day'),
                                  (five[1:],False,'slot_conflict'),(five[::-1],False,'slot_conflict')):
            result = q.compare_five(hours,subset,edge,all_bars)
            self.assertEqual(result['five_status'],status)
            self.assertEqual(result['five_hours'],0)
        result = q.compare_five(hours,five,False,(2166,2170,2159,2168,121))
        self.assertEqual(result['five_hour_matches'],1)
        self.assertEqual(result['five_sina_volume_gap'],-1)
        self.assertEqual(result['five_close_gap_ticks'],-1)
        five[-1] = ('11:30:00',(2166,2170,2159,2168,10))
        result = q.compare_five(hours,five,False,all_bars)
        self.assertEqual(result['five_status'],'bar_conflict')
        self.assertEqual(result['five_hour_matches'],0)

    def test_missing_is_distinct_from_agreement(self):
        rows = [dict(open_gap_ticks=g,close_gap_ticks=g,halt_notice=False,a02_usable=False,bars=1)
                for g in [None,-2,-1,0,1,3]]
        stats = q.summarize(rows)
        self.assertEqual(stats['days'],6)
        self.assertEqual(stats['open']['observed'],5)
        self.assertEqual(stats['close']['rate'],.8)
        self.assertEqual(stats['open']['one'],2)
        self.assertEqual(stats['open']['larger'],2)
        self.assertEqual(stats['open']['sum_ticks'],7)

    def test_frozen_archive(self):
        stats,rows = q.run()
        json.dumps(stats,allow_nan=False)
        self.assertEqual(len(rows),len(set((r['symbol'],r['day']) for r in rows)))
        self.assertEqual(len(rows),1140)
        self.assertEqual(stats['overall']['bars'],4451)
        self.assertEqual(stats['overall']['a02_usable'],749)
        self.assertEqual(stats['overall']['halted'],101)
        self.assertEqual([(x['symbol'],x['day'],x['open_gap_ticks']) for x in stats['open_conflicts']],
                         [('510880','2026-06-25',-1),('511260','2026-06-25',-1)])
        self.assertEqual([(k,v['close']['different']) for k,v in stats['groups'].items()],
                         [('SH_before',296),('SH_after',2),('SZ',0)])
        subset = stats['five']
        self.assertEqual((subset['observed_days'],subset['complete_days']),(115,110))
        self.assertEqual((subset['matched'],subset['hours']),(402,402))
        event = stats['event']
        self.assertEqual(event['five_total'],event['sina_daily'])
        self.assertEqual(event['five'][0],('10:35:00',(2166,2171,2162,2171,19260400)))
        self.assertFalse(event['summary']['a02_usable'])
        self.assertEqual(event['sina_daily'][4]-event['tx_daily'][4],11)


if __name__=='__main__':
    unittest.main()
