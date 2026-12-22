"""T01 regression tests. Synthetic balances and candles, frozen offline arithmetic."""
from copy import deepcopy
import unittest

import replay_attribution as replay
from trade_filter_20261219 import install,small_add


class AddTests(unittest.TestCase):
    def setUp(self):
        self.model = replay.engine()
        self.state = self.model.initial()
        self.state['shadow'] = [dict(cash=40000.,q=1000),dict(cash=35000.,q=1500)]
        self.state['A'].update(cash=75000.,q=[1000,1500,0,0,0,0])
        self.hist = [[str(i),[10.]*6,[10.]*6,[1000000]*6] for i in range(20)]
        self.log = []
        self.target = [.28,.1]
        self.calls = 0
        def fixed(*args):
            self.calls += 1
            return dict(target=self.target.copy())
        self.model.targets = fixed

    def plan(self,turn=False):
        self.hist[-1][0] = str(int(self.hist[-1][0])+1)
        return self.model.planned(self.hist,self.state,{},turn)

    def test_confirmation_and_unchanged_sell(self):
        old = deepcopy(self.state)
        install(self.model,'C',self.log)
        one = self.plan()
        self.assertEqual(one['A'][:2],[0,-1000])
        self.assertEqual(one['signal']['target'],self.target)
        self.assertEqual(self.plan()['A'][:2],[400,-1000])
        self.assertEqual(self.calls,2)
        self.assertEqual(self.state,old)
        self.assertEqual([x['skipped'] for x in self.log],[True,False])

    def test_no_carry_through_a_gap(self):
        install(self.model,'C',self.log)
        self.plan()
        self.target = [.20,0.]
        self.assertEqual(self.plan()['A'][:2],[0,-1500])
        self.target = [.28,.1]
        self.assertEqual(self.plan()['A'][0],0)

    def test_floor_and_exact_boundary(self):
        install(self.model,'F',self.log)
        self.assertEqual(self.plan(True)['A'][0],0)
        self.assertEqual(self.plan()['A'][0],0)
        self.target[0] = .30
        self.assertEqual(self.plan()['A'][0],500)
        self.assertEqual(len(self.log),2)

    def test_opening_and_correction_are_exempt(self):
        plan = dict(A=[100],shadow=[100])
        self.assertTrue(small_add(self.state,plan,0,10))
        self.state['A']['q'][0] = 0
        self.assertFalse(small_add(self.state,plan,0,10))
        self.state['shadow'][0]['q'] = 0
        self.assertFalse(small_add(self.state,plan,0,10))

    def test_monthly_cash_reservations_recomputed(self):
        self.state['A']['cash'] = 26000.
        before = self.plan(True)
        install(self.model,'F',self.log)
        after = self.plan(True)
        self.assertEqual(before['A'][0],400)
        self.assertEqual(after['A'][0],0)
        self.assertGreater(sum(after['A'][2:]),sum(before['A'][2:]))

    def test_control_and_first_purchase(self):
        install(self.model,'U',self.log)
        self.assertEqual(self.plan()['A'][:2],[400,-1000])
        self.assertFalse(self.log[0]['skipped'])
