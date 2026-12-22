"""R01/R02, 20261218. Synthetic checks for timing, shared shock days and execution."""
from datetime import date, timedelta
from types import SimpleNamespace
import unittest

import risk_check_20261218 as quality
import risk_forecast_20261218 as risk


class QualityTests(unittest.TestCase):
    def test_common_rejection_rules(self):
        keys = [('518880',str(i)) for i in range(6)]
        daily = {k:dict(tradable='True',strict='True') for k in keys}
        daily[keys[4]]['strict'] = 'False'
        daily[keys[5]] = dict(tradable='False',strict='False')
        bars = {k:dict(open_5m=s) for k,s in zip(keys,['late','early','conflict','missing'])}
        self.assertEqual(set(quality.quality(daily,bars)),set(keys[:3]+keys[4:5]))
        with self.assertRaises(ValueError):
            quality.quality({},bars)

    def test_private_union_keeps_original_halts(self):
        def factory():
            return SimpleNamespace(replay=lambda *,blocked:blocked)
        original = SimpleNamespace(replay_module=factory)
        module = SimpleNamespace(g=original)
        base = {('513100','2026-12-01')}
        mask = {('511260','2026-12-01')}
        quality.install(module,mask)
        self.assertEqual(module.g.replay_module().replay(blocked=base),base|mask)
        self.assertEqual(original.replay_module().replay(blocked=base),base)
        self.assertEqual(len(base),1)

    def test_joint_event_timing(self):
        start = date(2022,12,1)
        dates = [(start+timedelta(days=i)).isoformat() for i in range(-61,21)]
        prices = {s:{} for s in risk.MAIN}
        for s in risk.MAIN:
            v = 1.
            for i,day in enumerate(dates,-61):
                v *= 1 + (.08 if i in (1,3,10) else .003*(-1)**i)
                prices[s][day] = (v,v,100)
        forecasts = {k:{day:dict.fromkeys(risk.MAIN,.12) for day in dates[61:-1]} for k in risk.RULES}
        daily = {k:[dict(day=day,A_nav=100+i,A_q_518880=int(i<2),A_q_513100=1)
                    for i,day in enumerate(dates[62:],1)] for k in risk.RULES}
        # Provide one complete interval in every annual slice used by diagnostics.
        for j in range(1,5):
            for i in range(5):
                day = date(2022+j,12,5+i).isoformat()
                for s in prices:
                    v = next(reversed(prices[s].values()))[1]*(1+.003*(-1)**i)
                    prices[s][day] = (v,v,100)
                for k in risk.RULES:
                    forecasts[k][daily[k][-1]['day']] = dict.fromkeys(risk.MAIN,.12)
                    daily[k].append(dict(day=day,A_nav=150,A_q_518880=0,A_q_513100=1))
        summary, fixed, events = risk.diagnostics(prices,start.isoformat(),forecasts,daily)
        self.assertEqual(summary['windows'],len(fixed)//2)
        self.assertEqual([x['day'] for x in events],[dates[62],dates[71]])
        first = events[0]
        self.assertEqual(first['symbol'],'518880')
        self.assertEqual(first['end'],dates[67])
        self.assertEqual(first['cut_B'],1)
        self.assertAlmostEqual(first['return_B'],106/101-1)
        self.assertAlmostEqual(first['realized'],(.08**2+4*.003**2)/5)


if __name__ == '__main__':
    unittest.main()
