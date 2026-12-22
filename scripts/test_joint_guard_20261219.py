"""J01. Synthetic tests for timing and one-sided risk limits."""
from copy import deepcopy
import unittest
from unittest.mock import patch
import joint_guard_20261219 as guard


def history(loss=(.011,.011)):
    # 60 simple returns alternating +1% and -1% before the observation.
    rows,price = [],100.
    for i in range(61):
        rows.append([str(i),[],[price,price],[100,100]])
        price *= (1.01 if i%2==0 else .99)
    rows.append(['61',[],[rows[-1][2][i]*(1-loss[i]) for i in range(2)],[100,100]])
    return rows


class ShockTests(unittest.TestCase):
    def test_requires_both(self):
        self.assertTrue(guard.shock(history()))
        self.assertFalse(guard.shock(history((.009,.50))))
        self.assertFalse(guard.shock(history((.20,-.03))))
        x = history()
        x[-2][3][1] = 0
        self.assertFalse(guard.shock(x))

    def test_no_overlap_or_extension(self):
        clock = guard.Clock()
        seq = []
        for i in range(7):
            h = history()
            h[-1][0] = str(61+i)
            seq.append(clock.step(h))
        self.assertEqual(seq,[('61',i) for i in range(1,6)]+[('66',1),('66',2)])
        with self.assertRaises(ValueError):
            clock.step(h)

    def test_pause_and_restore(self):
        clock = guard.Clock()
        for i in range(6):
            h = history() if i==0 else history((0.,0.))
            h[-1][0] = str(61+i)
            status = clock.step(h)
        self.assertEqual(status,('',0))

    def test_cap_keeps_exits_and_ex_adjustment(self):
        raw = dict(target=[.9,0.])
        st = dict(shadow=[dict(q=100,cash=900),dict(q=200,cash=800)])
        h = [['d',[],[10.,10.]]]
        before = deepcopy((raw,h,st))
        guarded = guard.limited('P',raw,h,st,{'518880':dict(amount=1.)})
        self.assertEqual(guarded['target'],[.5,0.])
        self.assertEqual((raw,h,st),before)
        self.assertIs(guard.limited('U',raw,h,st,{}),raw)

    def test_refresh_cannot_increase_risk(self):
        raw = dict(target=[.7,.8])
        st = dict(shadow=[dict(q=100,cash=1000),dict(q=0,cash=1000)])
        h = [['d',[],[10.,10.]]]
        with patch.object(guard.risk,'forecast',return_value=dict(target=[.1,.95])):
            updated = guard.limited('R',raw,h,st,{})
        self.assertEqual(updated['target'],[.1,0.])
