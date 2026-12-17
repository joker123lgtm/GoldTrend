"""V7.0 Q02, 20261217. Synthetic slot alignment and evidence counting."""
import unittest

from opening_check_20261217 import SOURCES, enrich


def sample(*observations, halt=False):
    symbol = '513100' if halt else '518880'
    row = dict(day='2026-12-01', symbol=symbol, first_price_match=False)
    for i, name in enumerate(SOURCES):
        end, price, qty = observations[i] if i < len(observations) else ('', None, None)
        row[name+'_first_end'] = end
        row[name+'_first_open'] = price
        row[name+'_first_qty'] = qty
    hour = dict(first_slot='11:30:00' if halt else '10:30:00', halt_notice=halt,
                first_open_ticks=2166, first_hour_shares=999, daily_open_ticks=2166)
    return row, {(symbol,row['day']):hour}


class OpeningCheck(unittest.TestCase):
    def test_invalid_reference_or_malformed_slot_cannot_pass(self):
        for source in (('09:35:01',2166,10), ('09:31',2166,10), ('',2166,10),
                       ('09:35',2166,-1), ('09:35',0,10)):
            row,hours = sample(source)
            with self.assertRaises(ValueError):
                enrich([row],hours,[])
        row,hours = sample(('09:35',2166,100))
        next(iter(hours.values()))['halt_notice'] = 'False'
        with self.assertRaises(ValueError):
            enrich([row],hours,[])

    def test_missing_delayed_and_regular(self):
        for src, expected in [(('', None, None),'missing'), (('09:35',2166,0),'missing'),
                              (('09:40',2166,100),'late'), (('09:35',2166,100),'match_single')]:
            with self.subTest(src=src):
                row,hours = sample(src)
                stats = enrich([row],hours,[])
                self.assertEqual(row['open_5m'],expected)
                self.assertEqual(row['open_60m'],'match')
                self.assertIsNone(row['same_slot_qty_gap'])
                self.assertEqual(stats['sessions']['open']['open_5m'],{expected:1})

    def test_delayed_disagreement_does_not_veto_earlier_quote(self):
        row,hours = sample(('09:35',2166,50),('',None,None),('09:40',2170,300))
        enrich([row],hours,[])
        self.assertEqual((row['open_5m'],row['yf_5m']),('match_single','late'))
        self.assertIs(row['first_price_match'],False)

    def test_timed_conflict_never_overruled(self):
        row,hours = sample(('09:35',2166,100),('09:35',2166,200),('09:35',2167,100))
        enrich([row],hours,[])
        self.assertEqual(row['open_5m'],'conflict')
        self.assertEqual(row['same_slot_qty_gap'],100)

    def test_resumption_keeps_quantities_separate(self):
        row,hours = sample(('10:35',2166,19260400),('10:35',2166,19252000),halt=True)
        stats = enrich([row],hours,[])
        self.assertEqual((row['open_5m'],row['open_60m']),('match_multi','match'))
        self.assertEqual(row['same_slot_qty_gap'],8400)
        self.assertEqual(stats['sessions']['open']['n'],0)
        self.assertEqual(stats['sessions']['reopen']['qty_different'],1)

    def test_early_bar_flags_schedule_contradiction(self):
        row,hours = sample(('09:35',2166,100),('10:35',2166,100),halt=True)
        next(iter(hours.values()))['first_slot'] = '10:30:00'
        enrich([row],hours,[])
        self.assertEqual((row['open_5m'],row['open_60m']),('early','early'))
        self.assertEqual(row['same_slot_sources'],1)
        self.assertIsNone(row['same_slot_qty_gap'])

    def test_rules_share_one_observation_and_outside_is_unknown(self):
        row,hours = sample(('10:35',2166,100),halt=True)
        trades = [dict(rule=r,day=row['day'],symbol=row['symbol'],notional_ticks=216600)
                  for r in ('B','S','V')]
        trades.append(dict(rule='B',day='2025-12-01',symbol='513100',notional_ticks=1000))
        report = enrich([row],hours,trades)['orders']
        cur = report['2026']
        self.assertEqual((cur['n'],cur['dates'],cur['symbol_days'],cur['cny']),(3,1,1,649.8))
        self.assertEqual(report['B']['five_years']['cny'],217.6)
        self.assertEqual(report['B']['reopen']['open_5m']['match_single']['n'],1)
        self.assertEqual(trades[-1]['open_60m'],'outside')
        self.assertIsNone(trades[-1]['same_slot_sources'])
        self.assertEqual(set(trades[0]),set(trades[-1]))

    def test_denominators_cannot_silently_shrink(self):
        row,hours = sample()
        with self.assertRaises(ValueError):
            enrich([row,row],hours,[])
        with self.assertRaises(ValueError):
            enrich([],hours,[])
        with self.assertRaises(ValueError):
            enrich([row],hours,[dict(rule='B',day=row['day'],symbol='513100',notional_ticks=1000)])


if __name__ == '__main__':
    unittest.main()
