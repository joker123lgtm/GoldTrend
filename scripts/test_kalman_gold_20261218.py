"""K01: causal price filters, independent of any trading or audit files."""
from copy import deepcopy
from math import fsum, sin
import unittest

import kalman_gold_20261218 as k


class KalmanTests(unittest.TestCase):
    def test_steady_state_covariance(self):
        # Independent prediction/update of both states and all covariance entries.
        a, b = k.ALPHA, k.BETA
        q = b*b/(1-a)
        p, c, v = a, b, a*b/(1-a)
        prices = [5 + sin(i/23) + i/100 for i in range(340)]
        level, slope = prices[0], 0.
        for x in prices[1:]:
            u, w = p+2*c+v, c+v
            gain, speed = u/(1+u), w/(1+u)
            self.assertAlmostEqual(gain, a, places=13)
            self.assertAlmostEqual(speed, b, places=13)
            p, c, v = (1-gain)*u, (1-gain)*w, v+q-speed*w
            forecast = level+slope
            level, slope = forecast+gain*(x-forecast), slope+speed*(x-forecast)
        self.assertAlmostEqual(slope, k.slopes(tuple(prices))[0], places=13)

    def test_lag_of_price_increments(self):
        sma = [min(i/30, 1) - i/120 for i in range(1, 120)]
        self.assertAlmostEqual(fsum(i*w for i,w in enumerate(sma))/fsum(sma), 49)
        self.assertAlmostEqual(k.ALPHA/k.BETA - 1, 49)
        # An isolated +1 price step. Tail beyond the planning window is
        # included here only to check the analytic infinite-history moment.
        weights = [k.slopes((0.,) + (1.,)*i) for i in range(1, 1601)]
        for series in zip(*weights):
            self.assertAlmostEqual(fsum(series), 1, places=10)
            self.assertAlmostEqual(fsum(i*w for i,w in enumerate(series)), 49, places=8)

    def test_constant_and_monotone_windows_and_no_mutation(self):
        signal = dict(target=[.31,.62], votes=.4, sigma=[.20,.10])
        for step in (0, .01, -.01):
            hist = [[i, None, [10+i*step]] for i in range(340)]
            original = deepcopy((hist, signal))
            for rule in ('K','E'):
                result = k.rule_signal(rule,signal,hist)
                self.assertEqual(result['votes'], float(step>0))
                self.assertAlmostEqual(result['target'][0], .30 if step>0 else 0)
                self.assertEqual(result['target'][1], .62)
                self.assertEqual((hist,signal), original)

    def test_finite_history_and_isolation(self):
        study = k.study_module()
        self.assertIsNot(study.rule_signal, k.batch.gold.rule_signal)
        with self.assertRaises(ValueError):
            study.rule_signal('K', {}, [[None,None,[1.]]]*341)
        prices = tuple(float(i) for i in range(340))
        self.assertEqual(k.slopes(prices), tuple(-s for s in k.slopes(tuple(-x for x in prices))))
        with self.assertRaises(ValueError):
            study.rule_signal('tuned', {}, [])


if __name__ == '__main__':
    unittest.main()
