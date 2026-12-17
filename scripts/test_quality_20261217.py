"""V7.0 Q01 20261217. Offline only. Include the native-quote pipeline identity check."""
from hashlib import sha256
import json
import unittest

import quality_audit_20261217 as a
import quality_daily_20261217 as q


class PrecisionTests(unittest.TestCase):
    def test_tick_vs_price_conflict(self):
        for i in ['2.166010','2.16599',2.165999889]:
            self.assertEqual(q.tick(i),2166)
        for i in ['2.166011','2.165989',2.1665,0,-1,'NaN','Infinity']:
            with self.assertRaises(ValueError):
                q.tick(i)
        self.assertEqual(q.decode([2,1,1,2,100])[0],'invalid')
        self.assertEqual(q.decode([1,1,1,1,0])[0],'zero')
        self.assertEqual(q.decode([1,1,1,1,None])[0],'missing')
        self.assertEqual(q.decode([1,1,1,1,1.9])[0],'invalid')

    def test_conflicts_survive_majority(self):
        ok = q.decode([1,2,1,2,100])
        other = q.decode([1.001,2,1,2,100])
        r = q.compare('518880',q.END,dict(tx=ok,sina=ok,em=ok,yf=other))
        self.assertTrue(r['old'] and r['corroborated'])
        self.assertEqual(r['conflict'],'yf')
        self.assertFalse(r['clear'] or r['strict'])
        self.assertIsNone(r['checked_open'])
        self.assertEqual(r['yf_max_tick_gap'],1)

    def test_zero_is_not_a_vote_or_tradability(self):
        ok = q.decode([1,2,1,2,100])
        zero = q.decode([1,2,1,2,0])
        r = q.compare('159985',q.END,dict(tx=ok,em=ok,sina=zero))
        self.assertTrue(r['clear'])
        self.assertFalse(r['old'] or r['strict'])
        self.assertIn('sina_zero',r['flags'])
        split = q.compare('513100',q.SPLIT,dict(yf=zero),'split')
        self.assertFalse(split['tradable'] or split['clear'])
        with self.assertRaises(ValueError):
            q.compare('513100',q.END,{})

    def test_rounding_to_lots(self):
        base = q.decode([1,1,1,1,200])
        pairs = [q.compare('518880',q.END,dict(tx=base,sina=q.decode([1,1,1,1,n])))
                 for n in (149,150,200,249,250,400)]
        info = q.stats(pairs)['sina']
        self.assertEqual((info['volume_equal'],info['rounded_to_tx'],info['within100']),(1,3,5))

    def test_slot_mapping_and_placeholder(self):
        self.assertEqual(a.slot_end('10:30:00'),'10:35')
        self.assertNotIn(a.slot_end('11:30:00'),a.SLOTS)
        with self.assertRaises(ValueError):
            a.slot_end('10:31:00')
        self.assertEqual(len(a.SLOTS),48)
        self.assertEqual(a.first_positive({'09:35':(1,1,1,1,0),'10:35':(2,2,2,2,20)}),'10:35')
        self.assertFalse(a.first_positive({'09:35':(1,1,1,1,0)}))

    def test_label_and_duplicate_protection(self):
        obj = dict(data=dict(code='518880',market=1,decimal=3,
                     klines=['2025-09-10,2.111,2.113,2.120,2.101,100,21114']*2))
        with self.assertRaises(ValueError):
            list(q.east(obj,'518880'))
        with self.assertRaises(ValueError):
            list(q.east(obj,'513100'))

    def test_capacity_excludes_execution_day(self):
        days = ['2026-12-01','2026-12-02']
        daily = {('518880',d):dict(day=d,tradable=True,strict=i==0,sina='zero' if i else 'valid')
                 for i,d in enumerate(days)}
        t = dict(day=days[1],symbol='518880',signal_day=days[0])
        a.annotate_windows([t],daily)
        self.assertEqual(t['volume_days_checked'],1)
        self.assertEqual(t['sina_zero_in_window'],'')

    def test_frozen_paths_and_scope(self):
        rows,summary,minutes,raw = q.panel()
        self.assertEqual(len(rows),6060)
        self.assertEqual(summary['total']['strict'],6030)
        self.assertEqual(summary['common']['strict'],1200)
        self.assertEqual(summary['total']['yf']['status']['split_scale'],22)
        self.assertEqual(len({(x['symbol'],x['day']) for x in rows}),6060)
        daily = {(x['symbol'],x['day']):x for x in rows}
        bars,aligned,_ = a.align(raw,minutes,daily)
        self.assertEqual(aligned['event']['sina_first_qty']-aligned['event']['em_first_qty'],8400)
        self.assertEqual(aligned['excluded_1m']['count'],120)
        inputs = a.allocation_hours.inputs()
        _,hour_rows = a.h.run(inputs)
        hours = {(x['symbol'],x['day']):x for x in hour_rows}
        trades,_ = a.orders(daily,hours,{(x['symbol'],x['day']):x for x in bars})
        evidence = a.opening.enrich(bars,hours,trades)
        self.assertEqual(evidence['sessions']['all']['same_slot'],137)
        current = evidence['orders']['2026']['open_5m']
        self.assertEqual((current['match_multi']['n'],current['match_multi']['symbol_days']),(3,1))
        self.assertEqual((current['late']['n'],current['missing']['n']),(2,93))
        delayed = [r['open_5m'] for r in trades if r['day']=='2026-11-02' and r['symbol']=='511260']
        self.assertEqual(delayed,['late','late'])
        before = sha256(json.dumps(inputs[0],sort_keys=True).encode()).hexdigest()
        result = a.substitute(rows,inputs)
        self.assertEqual(sha256(json.dumps(inputs[0],sort_keys=True).encode()).hexdigest(),before)
        self.assertEqual(len(result['checked_files']),9)
        self.assertTrue(all(z==0 for d in result['delta'].values() for z in d.values()))


if __name__=='__main__':
    unittest.main()
