"""GoldTrend V7.0 G02 20261217. Synthetic checks, no live state or network."""
import unittest

import gold_trend_20261217 as t
import gold_venue_20261217 as v


def bar(day,op=8.,close=9.,volume=1e6):
    return [day,[op]*6,[close]*6,[volume]*6]


class VenueTests(unittest.TestCase):
    def setUp(self):
        self.api = t.g.replay_module()
        self.engine = self.api.engine()
        self.state = self.engine.initial()
        for key in ('A','B'):
            self.state[key]['q'][0] = 127
        self.state['shadow'][0]['q'] = 127

    def test_conversion_only_after_record(self):
        with self.assertRaises(ValueError):
            v.convert([bar('2025-09-18')],self.state)
        self.assertEqual(self.state['A']['q'][0],127)
        hist = [bar('2025-09-18'),bar(v.RECORD,close=7.823)]
        first = self.state['A'].copy()
        event = v.convert(hist,self.state)
        self.assertEqual([v.units(i) for i in (0,1,127,12900,12200)],[0,1,121,12231,11568])
        self.assertEqual(self.state['shadow'][0]['q'],121)
        self.assertEqual(self.state['B']['q'][0],121)
        self.assertEqual(self.state['A']['cash'],first['cash'])
        self.assertEqual(self.state['A']['nav'],first['nav'])
        self.assertAlmostEqual(121*hist[-1][2][0]-127*7.823,event['A']['rounding_mark'])
        self.assertAlmostEqual(hist[0][1][0],8./v.RATIO)
        self.assertAlmostEqual(hist[0][3][0],1e6*v.RATIO)
        self.assertEqual(hist[0][2][1],9.)

    def test_round_lots_and_remainder(self):
        for n,want in [(173,100),(73,0),(-27,-27),(-25,0),(-100,-100),(-127,-127),(-125,-100)]:
            self.assertEqual(v.legal_order(127,n),want)
        with self.assertRaises(ValueError):
            v.legal_order(127,-128)

    def test_execution_and_failed_sale(self):
        v.install(self.api,self.engine)
        for qty,volume,op,done in [(-27,0.,8.,0),(-27,1e6,6.,0),(-27,1e6,8.,-27),
                                   (-100,1e6,8.,-100),(-127,1e6,8.,-127),(100,1e6,8.,100)]:
            with self.subTest(qty=qty,op=op,volume=volume):
                st = self.engine.initial()
                for key in ('A','B'):
                    st[key]['q'][0] = 127
                st['shadow'][0]['q'] = 127
                plan = dict(source=v.RECORD,turn=False,ex={},limit=[10]*6,up=[10]*6,down=[6]*6,
                            shadow=[qty,0],A=[qty]+[0]*5,B=[qty]+[0]*5,note='')
                self.engine.settle(st,plan,bar(v.EX,op=op,volume=volume))
                self.assertEqual(st['shadow'][0]['q'],127+done)
                for key in ('A','B'):
                    a = st[key]
                    self.assertEqual(a['q'][0],127+done)
                    self.assertAlmostEqual(a['cash'],100000-op*done-self.engine.fee(done,op))
                    self.assertAlmostEqual(a['nav'],a['cash']+(127+done)*9.)

    def test_adjusted_order_reserves_and_namespace(self):
        self.engine.planned = lambda *args:dict(shadow=[173,0],A=[173]+[0]*5,B=[100]+[0]*5,constrained=True)
        v.install(self.api,self.engine)
        plan = self.engine.planned([bar(v.EX)],self.state,{},False)
        self.assertEqual([plan[k][0] for k in ('shadow','A','B')],[100]*3)
        self.assertFalse(plan['constrained'])
        self.assertEqual(self.api.SYMBOLS[0],v.OTHER)
        self.assertEqual(t.r.SYMBOLS[0],v.GOLD)
        self.assertEqual(t.r.engine().S[0],v.GOLD)


class RuleTests(unittest.TestCase):
    def test_signal_changes_only_requested_leg(self):
        s = dict(sigma=[.24,.12],target=[.03,.46])
        h = [bar(v.RECORD)]*120
        self.assertIs(t.rule_signal('B',s,h),s)
        self.assertEqual(t.rule_signal('S',s,h)['target'],[0.,.46])
        self.assertEqual(t.rule_signal('V',s,h)['target'],[.25,.46])
        h[-1] = bar(v.RECORD,close=10.)
        self.assertEqual(t.rule_signal('S',s,h)['target'],[.25,.46])
        self.assertEqual(s['target'],[.03,.46])

    def test_target_diagnostic_is_asof(self):
        ref = dict(day=v.RECORD,gold=.48,nas=.23)
        self.assertEqual(t.rule_signal('H',{},[bar(v.RECORD)],ref)['target'],[.48,.23])
        with self.assertRaises(ValueError):
            t.rule_signal('H',{},[bar('2025-09-18')],ref)

    def test_drawdown_slices(self):
        rows = [{'A_pnl_'+v.GOLD:p} for p in (25,-10,12)]
        q = t.drawdown(['a','b','c','d'],[100,125,105,130],rows,v.GOLD)
        self.assertTrue(q['recovered'])
        self.assertAlmostEqual(q['gold_drop'],-10/125)
        self.assertAlmostEqual(q['gold_bounce'],12/105)
        self.assertFalse(t.drawdown(['a','b','c'],[100,125,105],rows[:2],v.GOLD)['recovered'])

    def test_joint_decision_fails_on_one_instrument(self):
        key = v.OTHER+'B-'+v.OTHER+'V'
        d = dict(cagr=.003,mdd=0.,max_underwater=30,vol=0.,ret=dict.fromkeys(range(5),.01),
                 without=dict.fromkeys(range(5),.01))
        delta = {s:{key:d} for s in t.p.SCENARIOS}
        def verdict():
            return t.pass_tests(key,delta,{key:.001},{'63':{key:[.001,.01]}})
        passing = verdict()
        self.assertTrue(passing['economic'])
        d['without'][4] = -.0001
        results = {a+'-'+b:passing for a,b in t.PAIRS}
        results[key] = verdict()
        self.assertFalse(t.joint_tests(results)['V']['economic'])
        self.assertTrue(t.joint_tests(results)['S']['economic'])


if __name__=='__main__':
    unittest.main()
