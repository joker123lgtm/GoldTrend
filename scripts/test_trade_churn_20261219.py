"""V7.0, 20261219. Synthetic round-trip diagnostics only."""
from copy import deepcopy
import unittest

from trade_churn_20261219 import audit

GOLD, NAS = '518880', '513100'
DAYS = ['2022-01-'+d for d in ('07', '10', '11', '12', '13', '14', '17')]


def trade(i, qty, price=2., fee=5., symbol=GOLD):
    return dict(day=DAYS[i], symbol=symbol, account='A', filled=qty,
                open_proxy=price, cost=fee)


def data(*orders):
    return dict(daily=[dict(day=d) for d in DAYS], orders=list(orders))


class ChurnTests(unittest.TestCase):
    def test_lifo_partial_both_sides_and_no_mutation(self):
        source = data(trade(3, -300, 1., 9.), trade(2, -200, 4., 4.),
                      trade(0, 300, 2., 6.), trade(1, 100, 3., 5.))
        previous = deepcopy(source)
        summary, rows = audit(source)
        self.assertEqual(source, previous)
        self.assertEqual([(r['buy_day'], r['shares']) for r in rows],
                         [(DAYS[1], 100), (DAYS[0], 100), (DAYS[0], 200)])
        self.assertEqual([r['buy_fee'] for r in rows], [5., 2., 4.])
        self.assertEqual([r['sell_fee'] for r in rows], [2., 2., 6.])
        self.assertEqual(summary['total'], summary[GOLD])
        self.assertEqual(summary[GOLD], dict(trades=4, cost=24., buys=2, matched_buys=2,
                                              matches=3, principal=900., gross=100.,
                                              fees=21., net=79.))

    def test_inclusive_five_trading_days(self):
        summary, rows = audit(data(trade(0, 300), trade(5, -100), trade(6, -200)))
        self.assertEqual([(r['sessions'], r['shares']) for r in rows], [(5, 100)])
        self.assertEqual(summary['total']['matched_buys'], 1)

    def test_split_only_affects_nasdaq(self):
        source = data(trade(3, 100), trade(5, -100), trade(3, 100, symbol=NAS),
                      trade(5, -500, symbol=NAS), trade(5, -100, symbol='511260'))
        for omit_split_day in (False, True):
            if omit_split_day:
                source['daily'].pop(4)
            summary, rows = audit(source)
            self.assertEqual(summary[NAS]['matched_buys'], 0)
            self.assertEqual(summary['total']['trades'], 4)
            self.assertEqual([r['symbol'] for r in rows], [GOLD])

    def test_distinct_buys_and_skipped_requests(self):
        source = data(trade(0, 100), trade(1, 0, fee=0.), trade(2, -100),
                      trade(0, 100, symbol=NAS), trade(1, -100, symbol=NAS))
        summary, rows = audit(source)
        self.assertEqual(summary['total']['matched_buys'], 2)
        self.assertEqual(summary['total']['trades'], 4)
        self.assertEqual(summary['total']['net'], -20.)
        self.assertEqual([r['symbol'] for r in rows], [NAS, GOLD])

    def test_reject_ambiguous_orders(self):
        for orders in ((trade(0, 100), trade(0, 100)), (trade(0, 0),),
                       (trade(4, 100, symbol=NAS),), (trade(0, 100, fee=-1),),
                       (dict(trade(0, 100), account='B'),), (trade(0, 1.5),)):
            with self.assertRaises(ValueError):
                audit(data(*orders))
