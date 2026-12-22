"""M01 unit checks and optional frozen-receipt regression checks."""
import unittest
from medical_data_20261219 import RECEIPTS, load, screen, choose, signal
from medical_20261219 import replay, stats, costs, redemption
from medical_screen_20261219 import explain


class Medical(unittest.TestCase):
    def test_redemption(self):
        for s, rates in (("001717", [.015,.0075,.005,.003,0]),("110023",[.015,.005,.005,.0025,0])):
            self.assertEqual([redemption(s,d) for d in (6,7,30,365,730)],rates)

    def test_fee_floor(self):
        self.assertAlmostEqual(costs(1000,False),5.2)
        self.assertAlmostEqual(costs(30000,True),39)

    def test_tie_and_cash(self):
        self.assertEqual(choose([]),"")
        self.assertEqual(choose([dict(eligible=True,code=s,return63=.1) for s in ["b","a"]]),"a")

    def test_no_future(self):
        days = list(range(101))
        bars = {"110023":{i:dict(close=1.) for i in days}}
        bars["110023"][100]["close"] = 2.
        self.assertFalse(signal("110023",days,bars,99)["eligible"])
        self.assertTrue(signal("110023",days,bars,100)["eligible"])
        with self.assertRaises(ValueError):
            signal("110023",days,bars,98)

    def test_recovery(self):
        import numpy as np
        result = stats(np.array([100.,90.,100.,99.,97.]),[f"2026-12-0{i}" for i in range(1,6)])
        self.assertEqual(result["underwater_sessions"],2)
        self.assertEqual(result["open_underwater"],2)
        self.assertAlmostEqual(result["max_drawdown"],-.1)


@unittest.skipUnless((RECEIPTS/"manifest.json").is_file(),"requires local M01 receipts")
class Frozen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.days, cls.bars, cls.audit = load()

    def test_watchlist(self):
        rows = screen(self.days,self.bars)
        self.assertEqual([r["code"] for r in rows if r["screen_pass"]],["512010"])
        self.assertIn("5000", explain(next(r for r in rows if r["code"]=="600436")))

    def test_replay(self):
        nav, journal, orders, signals = replay("M",self.days,self.bars)
        self.assertEqual(len(journal),1212)
        self.assertEqual([t["day"] for t in orders if not t["filled"]],["2024-10-08"])
        self.assertTrue(all(t["signal_day"]<t["day"] and t["units"]%100==0 for t in orders))
        self.assertTrue(all(t["units"]<t["cap"] for t in orders))
        self.assertAlmostEqual(nav[-1],99998.5521)
        self.assertEqual(signals[-1]["target"],"512010")
        self.assertTrue(all(r["cash"]>=0 for r in journal))

    def test_switch_delay(self):
        for rule, delay in (("F",5),("M",1)):
            _, _, orders, _ = replay(rule,self.days,self.bars)
            gaps = [self.days.index(b["day"])-self.days.index(a["day"]) for a,b in zip(orders,orders[1:])
                    if a["signal_day"]==b["signal_day"]]
            self.assertEqual(set(gaps),{delay})

    def test_turnover_and_cost(self):
        for rule in "PSMF":
            base = replay(rule,self.days,self.bars)
            high = replay(rule,self.days,self.bars,True)
            self.assertGreater(base[0][-1],high[0][-1])
            self.assertAlmostEqual(sum(t["fee"] for t in base[2]),sum(j["cost"] for j in base[1]))
