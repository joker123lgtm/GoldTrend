"""R01, 20261218. Synthetic tests for information time, filters and split handling."""
from datetime import date, timedelta
from math import exp, sqrt
from statistics import stdev
import unittest

import risk_forecast_20261218 as risk


class ForecastTests(unittest.TestCase):
    def test_constant_squares_and_kalman_variance(self):
        x = [.01, -.01]*126
        for rule in 'EWG':
            self.assertAlmostEqual(risk.dynamic(x,rule), .0001, places=15)
        self.assertAlmostEqual(risk.BIAS, -.21313409122891197)
        self.assertAlmostEqual(risk.R, .4903577561002349)
        self.assertAlmostEqual((risk.P+risk.Q)/(risk.P+risk.Q+risk.R),risk.GAIN)
        self.assertAlmostEqual(risk.dynamic(x,'K'), .0001*exp(-risk.BIAS+(risk.P+risk.Q)/2))
        with self.assertRaises(ValueError):
            risk.dynamic([0.]*252,'K')

    def test_garch_reversion_and_shock(self):
        x = [.01]*251+[.03]
        target = sum(r*r for r in x)/252
        h = target
        for r in x:
            h = .05*target + .05*r*r + .90*h
        forecasts = [h]
        for _ in range(4):
            forecasts.append(.05*target + .95*forecasts[-1])
        self.assertAlmostEqual(risk.dynamic(x,'G'),sum(forecasts)/5,places=15)
        self.assertAlmostEqual(risk.dynamic(x,'E'),.94*.0001 + .06*.0009)
        for rule in 'WEGK':
            self.assertEqual(risk.dynamic(x,rule),risk.dynamic([.30]+x,rule))

    def test_last_week_cutoff_and_policy_unchanged(self):
        last = date(2024,1,12)  # Friday
        dates = [last-timedelta(days=i) for i in range(500)]
        trading = [d for d in dates if d.weekday() < 5][:340][::-1]
        hist = [[d.isoformat(),None,[10.+i%7, 20.+i%8]] for i,d in enumerate(trading)]
        sigma = []
        for j in [0,1]:
            seq = [x[2][j] for x in hist[-66:-5]]
            sigma.append(stdev(b/a-1 for a,b in zip(seq,seq[1:]))*sqrt(252))
        def call(rule):
            s = dict(vol_date='2024-01-05', weak=True, fed_bp=50, votes=.8, sigma=sigma)
            s['target'] = risk.targets(s, sigma, hist[-1][2][1] > hist[-253][2][1])
            result = risk.forecast(rule,s,hist)
            self.assertEqual(result['votes'],.8)
            self.assertEqual(result['vol_date'],'2024-01-05' if rule in 'BW' else '2024-01-12')
            self.assertEqual(result['fed_bp'],50)
            return result['sigma']
        before = {k:call(k) for k in risk.RULES}
        hist[-1][2][0] *= 2
        for rule in risk.RULES:
            after = call(rule)
            self.assertEqual(before[rule][1],after[1])
            self.assertEqual(before[rule][0] == after[0],rule in 'BW')

    def test_split_no_spurious_crash(self):
        a,b,c = '2022-01-12',risk.SPLIT,'2022-01-14'
        prices = {'518880':dict.fromkeys([a,b,c], (1,1,1)),
                  '513100':{a:(1,5.192,1),c:(1,1.015,1)}}
        obs = risk.marks(prices,[a,b,c])
        self.assertEqual(obs[b]['513100'],0)
        self.assertAlmostEqual(obs[c]['513100'],1.015/(5.192/5)-1)
        self.assertNotIn(b,prices['513100'])

    def test_loss_units_and_invalid_input(self):
        self.assertEqual(risk.loss(.12,.12),0)
        self.assertAlmostEqual(risk.loss(.02,.05),risk.loss(.02*252,.05*252))
        with self.assertRaises(ValueError):
            risk.loss(.003,0)
        with self.assertRaises(ValueError):
            risk.estimate((1.,)*252,'K')


if __name__ == '__main__':
    unittest.main()
