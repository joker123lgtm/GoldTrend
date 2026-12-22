"""M02 unit and local ledger checks."""
import unittest
import numpy as np
from medical_group_20261219 import (ETF, FUND, STOCK, RECEIPTS, select, fee, frozen, features,
                                     replay, exchange_order, RULES)
from medical_study_20261219 import validate_old, analyze, START, END


def sample():
    return {s:dict(day="2025-12-01",eligible=True, price=40., spread=.1, liquid=True,
                   mom=.1, adjusted=.5, vol=.3, down=.1) for s in ETF | FUND | STOCK}


class Rules(unittest.TestCase):
    def test_breadth(self):
        f = sample()
        f["512170"]["eligible"] = f["512010"]["eligible"] = False
        self.assertEqual(select("H",f),("",0.))
        self.assertEqual(select("M",f),("515120",.3))
        f["512010"]["eligible"] = True
        self.assertEqual(select("H",f),("512010",.3))

    def test_volatility_only(self):
        f = sample()
        self.assertEqual(select("V",f),("512010",.2))
        self.assertEqual(select("D",f),("512010",.3))
        f["512010"]["vol"] = 0.
        self.assertEqual(select("V",f),("512010",.3))

    def test_different_rank(self):
        f = sample()
        f["512170"]["adjusted"] = f["515120"]["spread"] = 1.
        self.assertEqual(select("R",f)[0],"512170")
        self.assertEqual(select("A",f)[0],"515120")
        self.assertEqual(select("M",f)[0],"512010")

    def test_hold_qualified_fund(self):
        f = sample()
        self.assertEqual(select("L",f,"110023")[0],"110023")
        f["110023"]["eligible"] = False
        self.assertEqual(select("L",f,"110023")[0],"001717")

    def test_stock_lot_with_fee(self):
        f = sample()
        for s in STOCK:
            f[s]["price"] = 50.
        self.assertEqual(select("G",f),("",0.))
        f["600276"]["price"] = 49.
        self.assertEqual(select("X",f)[0],"600276")
        for s in ETF:
            f[s]["eligible"] = False
        self.assertEqual(select("X",f),("",0.))

    def test_jump_exceeds_budget(self):
        bars = {"600276":{i:dict(close=49.,open=51.,shares=1000000) for i in range(21)}}
        row = exchange_order("600276",bars,list(range(21)),20,0,5000,100000,"normal")
        self.assertEqual(row[4],"budget")

    def test_tax_and_tick(self):
        def charge(day):
            return fee("600276",day,40,100,True,"normal")
        self.assertAlmostEqual(charge("2023-08-25")-charge("2023-08-28"),2.)
        self.assertEqual(fee("512010","2022-04-01",.4,10000,False,"tick"),15.)


@unittest.skipUnless((RECEIPTS/"manifest.json").exists(),"local frozen inputs needed")
class Books(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.days,cls.bars,cls.inputs,cls.audit = frozen()

    def test_prefix(self):
        for day in self.inputs:
            i = self.days.index(day)
            self.assertEqual(features(self.days[:i+1],self.bars,i),self.inputs[day])

    def test_old_paths(self):
        for case in ("normal","expensive"):
            for rule in "PSMF":
                nav,_,orders,_ = replay(rule,self.days,self.bars,self.inputs,case)
                validate_old(rule,case,self.days,self.bars,nav,orders)

    def test_stock_accounting(self):
        nav,j,events,_ = replay("X",self.days,self.bars,self.inputs)
        self.assertEqual({x["code"] for x in events},{"600276"})
        self.assertAlmostEqual(sum(x["div"] for x in j),16)
        self.assertAlmostEqual(nav[-1],100566.8101)
        self.assertTrue(np.array_equal(nav,replay("G",self.days,self.bars,self.inputs)[0]))

    def test_all_books(self):
        window = self.days[self.days.index(START):self.days.index(END)+1]
        for k in RULES:
            nav,j,orders,plans = replay(k,self.days,self.bars,self.inputs)
            self.assertTrue(all(t["signal_day"]<t["day"] for t in orders))
            self.assertTrue(all(t["units"]%100==0 for t in orders if t["code"] not in FUND))
            self.assertEqual(len(j),1212)
            self.assertEqual(len(plans),61)
            m = analyze(nav,window,j,orders)
            self.assertAlmostEqual(sum(m["attribution"].values()),nav[-1]-nav[0])
            for t in plans:
                if k in ("V","D") and t["target"] and t["target"]==t["held"]:
                    self.assertEqual(t["order"],abs(t["weight"]-t["actual"])>=.05)
