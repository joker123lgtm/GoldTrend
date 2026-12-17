"""V7.0 Q02 regression. Offline only, including the non-fill scenario."""
from copy import deepcopy
from statistics import stdev
import unittest

import quality_daily_20261217 as quotes
import replay_batch_20261217 as batch


class BatchReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, _, _, cls.halts, _, digest = batch.gold.p.evidence()
        cls.refs = batch.verify_inputs(digest, cls.halts)

    def test_cache_is_per_batch_and_keyed_by_exact_returns(self):
        job = batch.ReplayBatch(self.data, self.halts)
        samples = [0.001*i for i in range(60)]
        for _ in range(2):
            self.assertEqual(job.volatility(iter(samples)), stdev(samples))
        samples[-1] += 1e-14
        self.assertEqual(job.volatility(iter(samples)), stdev(samples))
        self.assertEqual((job.cache_info()['hits'], job.cache_info()['misses']), (1, 2))
        self.assertEqual(batch.ReplayBatch(self.data, self.halts).cache_info()['currsize'], 0)
        self.assertIs(batch.r.engine().stdev, stdev)

    def test_order_and_state_independence(self):
        job = batch.ReplayBatch(self.data, self.halts)
        for rule, mode in [('F','both'), ('S','normal'), ('V','expensive'), ('B','halt')]:
            metrics, tables = job.simulate(rule, mode)
            verified = batch.check_path(rule, mode, metrics, tables, self.refs)
            self.assertEqual(len(verified), 3)
            self.assertEqual(len(tables['orders']), metrics['trades'] + metrics['unfilled'])
        self.assertTrue(metrics['unfilled'])
        tables['orders'][0]['filled'] += 100
        with self.assertRaisesRegex(ValueError, 'replay difference'):
            batch.check_path('B', 'halt', metrics, tables, self.refs)

    def test_single_halt_preserves_preceding_ledger(self):
        job = batch.ReplayBatch(self.data, self.halts)
        _, reference = job.simulate('B')
        _, shocked = job.simulate('B','event')
        effect = batch.event_effect(reference, shocked)
        self.assertEqual(effect['blocked'], 0)
        self.assertEqual(effect['would_fill'], -16900)
        self.assertEqual(effect['next_fund_fill']['day'], '2026-12-02')
        changed = deepcopy(shocked)
        changed['daily'][0]['A_cash'] += 1
        with self.assertRaisesRegex(ValueError, 'past'):
            batch.event_effect(reference, changed)
        changed = deepcopy(shocked)
        changed['orders'][0]['requested'] += 100
        with self.assertRaisesRegex(ValueError, 'earlier'):
            batch.event_effect(reference, changed)

    def test_no_fallback_to_normal(self):
        job = batch.ReplayBatch(self.data, self.halts)
        for rule, scenario in [('X','normal'), ('F','other')]:
            with self.assertRaises(ValueError):
                job.simulate(rule, scenario)
        with self.assertRaisesRegex(ValueError, 'halt days'):
            batch.verify_inputs(self.refs[0]['inputs'], self.halts-{batch.EVENT})

    def test_rounding_to_zero_and_cache_type(self):
        for p in ('0.000001', 0.00001, 0.0005):
            with self.assertRaises(ValueError):
                quotes.tick(p)
        self.assertEqual(quotes.tick(1), 1000)
        self.assertEqual(quotes.tick('1.00001'), 1000)
        self.assertEqual(quotes.decode(['0.000001', 1, 1, 1, 100])[0], 'off_tick')


if __name__ == '__main__':
    unittest.main()
