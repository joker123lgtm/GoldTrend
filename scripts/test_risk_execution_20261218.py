"""R01, 20261218. Synthetic execution cases only."""
from copy import deepcopy
import json
import unittest

from risk_execution_20261218 import audit, GOLD, NASDAQ

D1, D2, D3 = '2025-03-03', '2025-03-04', '2025-03-05'


def order(day, symbol, qty, price=2., cost=5.04):
    return dict(day=day, account='A', symbol=symbol, requested=qty or 100, filled=qty,
                signal_day='2025-02-28', open_proxy=price, cost=cost if qty else 0.)


def tables(*orders):
    daily = [dict(day=d, A_fee=sum(t['cost'] for t in orders if t['day'] == d))
             for d in (D1, D2, D3)]
    return dict(daily=daily, orders=list(orders), signals=[])


class ExecutionTests(unittest.TestCase):
    def test_gross_turnover_floors_and_execution_dates(self):
        data = tables(order(D3, NASDAQ, -20000, 2., 14.), order(D2, NASDAQ, 0),
                      order(D1, NASDAQ, 100), order(D1, GOLD, -100, 3., 5.06),
                      order(D2, '511260', 100, 120., 7.40))
        original = deepcopy(data)
        out = audit(data, data, {D1, D2, D3})
        self.assertEqual(out['trades'], 4)
        self.assertAlmostEqual(out['cost'], 31.50)
        self.assertEqual(out['min_commission_fills'], 3)
        self.assertEqual((out['gold_trades'], out['nas_trades']), (1, 2))
        self.assertEqual(out['main_turnover'], 40500.)
        self.assertAlmostEqual(out['main_cost'], 24.10)
        self.assertEqual(out['main_changed_days'], 0)
        self.assertEqual(out['nas_halt_days'], [D1, D3])
        self.assertEqual(out['nas_halt_fills'], 2)
        self.assertEqual(out['nas_halt_unfilled'], 1)
        self.assertEqual(out['nas_halt_turnover'], 40200.)
        self.assertAlmostEqual(out['nas_halt_cost'], 19.04)
        self.assertEqual(out, json.loads(json.dumps(out, allow_nan=False)))
        self.assertEqual(data, original)

    def test_one_changed_day_for_two_sign_changes(self):
        a = tables(order(D1, GOLD, 100), order(D1, NASDAQ, -100), order(D2, NASDAQ, 0))
        b = tables(order(D1, GOLD, -100), order(D1, NASDAQ, 100), order(D3, '159985', 100))
        self.assertEqual(audit(a, b, {D2})['main_changed_days'], 1)
        self.assertEqual(audit(b, a, set())['main_changed_days'], 1)
        self.assertEqual(audit(tables(), a, set())['main_changed_days'], 1)

    def test_nonfill_does_not_count_as_minimum_or_turnover(self):
        out = audit(tables(order(D2, NASDAQ, 0)), tables(), {D2})
        self.assertEqual(out['nas_halt_days'], [])
        self.assertEqual(out['nas_halt_unfilled'], 1)
        for key in ('trades', 'cost', 'main_changed_days', 'main_turnover',
                    'nas_halt_fills', 'nas_halt_cost', 'min_commission_fills'):
            self.assertEqual(out[key], 0)

    def test_standard_rate_comparison_even_at_stressed_cost(self):
        # Gross 20,000 triggers the floor at 1.5 bp, but not at 3 bp.
        data = tables(order(D1, NASDAQ, -10000, 2., 26.))
        out = audit(data, tables(), {'2025-02-28'})
        self.assertEqual(out['min_commission_fills'], 1)
        self.assertEqual(out['nas_halt_fills'], 0)
        self.assertEqual(out['cost'], 26.)

    def test_alternate_venue_includes_odd_residual_sale(self):
        data = tables(order(D1, '159934', -95, 6., 5.114), order(D2, NASDAQ, 100))
        ref = tables(order(D2, NASDAQ, 100))
        result = audit(data, ref, set(), gold='159934')
        self.assertEqual(result['gold_trades'], 1)
        self.assertEqual(result['main_changed_days'], 1)
        self.assertEqual(result['main_turnover'], 770.)
        self.assertAlmostEqual(result['main_cost'], 10.154)
        with self.assertRaisesRegex(ValueError, 'mismatched gold'):
            audit(data, tables(order(D1, GOLD, -100)), set(), gold='159934')
        with self.assertRaisesRegex(ValueError, 'mismatched gold'):
            audit(data, ref, set())

    def test_reject_misaligned_or_invalid_ledgers(self):
        missing = tables()
        missing['daily'].pop()
        mismatch = tables(order(D2, NASDAQ, 100))
        mismatch['daily'][1]['A_fee'] += 1.
        mixed = tables(order(D2, GOLD, 100))
        mixed['orders'][0]['account'] = 'B'
        for invalid in (missing, mismatch, mixed,
                        tables(order(D1, GOLD, 100), order(D1, GOLD, 100)),
                        tables(order(D2, NASDAQ, 100, float('nan'))),
                        tables(order(D3, GOLD, 100, cost=-1.))):
            with self.assertRaises(ValueError):
                audit(tables(), invalid, set())


if __name__ == '__main__':
    unittest.main()
