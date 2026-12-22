"""R04, 20261218. Synthetic ledgers for the B/W bridge. No account or market files."""
from copy import deepcopy
from math import log1p
import unittest

from risk_attribution_20261218 import decompose, PARTS, SYMBOLS

DAYS = ('2022-01-12','2022-01-13','2022-01-14','2022-01-17')
NAS = '513100'


def example():
    series = {s:dict.fromkeys(DAYS,(1.,1.,1000)) for s in SYMBOLS}
    series[NAS] = {DAYS[0]:(10.,11.,1000), DAYS[2]:(2.3,2.,1000), DAYS[3]:(2.1,2.2,1000)}
    data = series, {DAYS[2]:{NAS:dict(amount=.1,pay=DAYS[3])}}, {}
    flat = dict(daily=[],orders=[])
    for d in DAYS:
        row = dict(day=d,A_nav=100000.,A_cash=100000.,A_div=0.,A_fee=0.,A_due=0.)
        row.update({'A_q_'+s:0 for s in SYMBOLS})
        row.update({'A_pnl_'+s:0. for s in SYMBOLS})
        flat['daily'].append(row)
    trial = deepcopy(flat)
    for i, qty, fee, price, request in [(0,100,5.,10.,100),(1,0,0.,11.,100),(2,-200,5.,2.3,-200)]:
        trial['orders'].append(dict(day=DAYS[i],account='A',symbol=NAS,filled=qty,
                                    requested=request,open_proxy=price,cost=fee,
                                    signal_day=DAYS[i-1] if i else '2022-01-11'))
    for row, (nav,cash,q,pnl,fee,div,due) in zip(trial['daily'],[
        (100095,98995,100,95,5,0,0),
        (100095,98995,500,0,0,0,0),
        (100100,99450,300,5,5,50,50),
        (100160,99500,300,60,0,0,0),
    ]):
        row.update(A_nav=nav,A_cash=cash,A_q_513100=q,A_pnl_513100=pnl,
                   A_fee=fee,A_div=div,A_due=due)
    return data,flat,trial


class AttributionTests(unittest.TestCase):
    def test_split_accrual_and_payment(self):
        data,b,w = example()
        prior = deepcopy((data,b,w))
        out, rows = decompose(data,b,w,2.)
        self.assertEqual(prior,(data,b,w))
        self.assertAlmostEqual(out['cagr_gap'],1.0016**.5-1)
        self.assertAlmostEqual(out['annual']['total']['net'],out['cagr_gap'])
        self.assertAlmostEqual(out['ending_gap'],160.)
        # The 100 shares bought at 10 become 500 after the halted session.
        # Selling 200 leaves 300 exposed to the day's -0.3 intraday move.
        self.assertEqual(rows[1]['log_gap'],0)
        self.assertAlmostEqual(rows[2]['intraday']/rows[2]['log_gap'],-90/5)
        self.assertAlmostEqual(rows[2]['dividend']/rows[2]['log_gap'],50/5)
        self.assertEqual(rows[3]['dividend'],0.)
        for part,value in zip(PARTS,(80.,40.,50.,-10.)):
            self.assertAlmostEqual(out['yuan'][NAS][part],value)
        for x in rows:
            self.assertAlmostEqual(sum(x[k] for k in PARTS),x['log_gap'])
            self.assertAlmostEqual(x[NAS+'_net'],x['log_gap'])
            self.assertAlmostEqual(x['log_gap'],log1p(x['weekly_return'])-log1p(x['baseline_return']))

    def test_equal_returns_and_reversed_labels(self):
        data,b,w = example()
        neutral,rows = decompose(data,w,w,1.25)
        self.assertEqual(neutral['cagr_gap'],0)
        self.assertTrue(all(r['log_gap']==0 for r in rows))
        fwd,_ = decompose(data,b,w,1.25)
        rev,_ = decompose(data,w,b,1.25)
        for key in PARTS:
            self.assertAlmostEqual(fwd['annual'][NAS][key],-rev['annual'][NAS][key])

    def test_zero_terminal_gap_can_have_offsetting_contributions(self):
        data,b,w = example()
        data[0][NAS][DAYS[3]] = (2.1,500/300,1000)
        w['daily'][-1].update(A_nav=100000.,A_pnl_513100=-100.)
        result,_ = decompose(data,b,w,2)
        self.assertAlmostEqual(result['annual']['total']['net'],0)
        self.assertAlmostEqual(result['annual_per_log'],.5)
        self.assertLess(result['annual'][NAS]['cost'],0)

    def test_inconsistent_input_is_rejected(self):
        for field in ('A_pnl_513100','A_due','A_div','A_cash','A_nav','A_q_513100','A_fee'):
            data,b,w = example()
            w['daily'][2][field] += 1
            with self.assertRaises(ValueError):
                decompose(data,b,w,1.)
        for field in ('filled','open_proxy','cost'):
            data,b,w = example()
            w['orders'][1][field] += 1
            with self.assertRaises(ValueError):
                decompose(data,b,w,1.)
        data,b,w = example()
        w['daily'].pop()
        with self.assertRaises(ValueError):
            decompose(data,b,w,1.)


if __name__ == '__main__':
    unittest.main()
