"""Tests of J01 common-start branch reporting with artificial NAV paths."""
import unittest

from joint_impact_20261219 import attach,group


class BranchTests(unittest.TestCase):
    def setUp(self):
        self.event = dict(day='0',open_day='1',end='5',open_nav=100.,post=.1,
                          worst=-.02, gap=.2, both=True)
        self.days = []
        for i in range(1,6):
            row = dict(step=i,day=str(i),start='0')
            for p in 'UPR':
                row[p+'_nav'] = (100,98,110,110,110)[i-1]
                row[p+'_fee'] = 0.
                row[p+'_fills'] = '[]'
            self.days.append(row)

    def test_earlier_drawdown_and_end_results(self):
        self.days[0]['R_fills']='[["518880",-100]]'
        self.days[1]['R_nav']=99.
        self.days[4]['R_nav']=107.
        result = attach(self.event,self.days)
        self.assertAlmostEqual(result['R_low_gap'],.01)
        self.assertAlmostEqual(result['R_gap'],-.03)
        self.assertFalse(result['P_change'])
        self.assertEqual(group([result])['worse'],dict(P=0,R=1))

    def test_unexplained_gain(self):
        self.days[4]['P_nav']+=1
        with self.assertRaises(ValueError):
            attach(self.event,self.days)

    def test_no_reordering(self):
        self.days[1],self.days[2]=self.days[2],self.days[1]
        with self.assertRaises(ValueError):
            attach(self.event,self.days)
