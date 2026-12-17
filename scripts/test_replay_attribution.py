"""Regression checks on closed sessions, never on the operational ledgers."""
import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy

import replay_attribution as replay


class Accounting(unittest.TestCase):
    def test_signed_fill_and_receivable(self):
        # Sell 100 of 200 at 11, collect an older receivable, accrue a new one.
        inventory = [0, 0, 200, 0, 0, 0]
        prev = (3015., 1000., inventory, 15.)
        plan = {"source":"2026-01-20", "A": [0,0,-100,0,0,0], "ex": {"510880": {"amount": .1}}}
        bar = ["2026-01-21", [11.]*6, [12.]*6, [10000]*6]
        account = {"deals": [["510880",-100,-100,11.,5.22]], "fee": 5.22,
                   "paid": 15., "ex": 20., "due": [("2026-01-26",20.)],
                   "cash": 2109.78, "nav": 3329.78, "q": [0,0,100,0,0,0]}
        def run():
            return replay.reconcile(prev,account,[10.]*6,bar,plan,"A",.00015,.0002)
        pnl,_ = run()
        self.assertAlmostEqual(pnl["510880"],314.78)
        account["nav"] += 15
        with self.assertRaisesRegex(ValueError,"Unexplained"):
            run()

    def test_warmup_and_split(self):
        history = [["2019-12-05", [5.]*6, [5.]*6, [50000]*6] for _ in range(340)]
        window = replay.planning_window(history,{3:62,5:0})
        self.assertEqual(window[-1][3][3],0)
        self.assertEqual(history[-1][3][3],50000)
        self.assertEqual(replay.planning_window(history,{3:63,5:63})[-1][3][3],50000)
        state = {"A":{"q":[0,200]}, "B":{"q":[0,100]}, "shadow":[{},{"q":300}]}
        replay.convert_nasdaq(state,history)
        self.assertEqual(state["A"]["q"][1]*history[-1][2][1],1000.)
        self.assertEqual(state["B"]["q"][1],500)
        self.assertEqual(state["shadow"][1]["q"],1500)
        self.assertEqual(history[-1][3][1],250000)

    def test_cash_principal_and_displacement(self):
        a = {"ending":100000,"cagr":0,"net_by_asset":dict.fromkeys(replay.SYMBOLS,0)}
        b = deepcopy(a)
        b["ending"] += 50
        b["net_by_asset"].update({"511360":80, "518880":-30})
        orders = [{"day":day,"account":"B","symbol":"511360","filled":q,"open_proxy":px}
                  for day,q,px in [("2021-01-01",100,100),("2022-01-01",-100,101)]]
        info = replay.cash_effect([{"day":"2023-01-01","constrained":True}],orders,a,b)
        self.assertEqual(info["other_net_change"],-30)
        self.assertAlmostEqual(info["after_1pct"],50-100*365/replay.YEAR)

    def test_order_status(self):
        t = {"day":"2026-12-01","symbol":"513100","filled":-100,"open_proxy":2.166}
        quotes = {("513100",t["day"]):dict(first_slot="10:35:00",status="halt_review")}
        replay.annotate([t],quotes)
        self.assertEqual(t["evidence"],"halt_review")
        replay.annotate([t],{})
        self.assertEqual(t["evidence"],"outside_window")


@unittest.skipUnless((replay.STORE/"goldtrend.sqlite").is_file() and (replay.APP/"model.py").is_file(),
                     "Requires local research data and the frozen arithmetic module")
class LocalRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with closing(sqlite3.connect((replay.STORE/"goldtrend.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            cls.data = replay.inputs(db)
        cls.result,cls.daily,cls.orders,cls.comparison = replay.run()

    def test_ledger(self):
        base = self.result["base"]
        self.assertEqual(base["V58"]["days"],2170)
        self.assertEqual(base["V58"]["trades"],421)
        self.assertAlmostEqual(base["V58"]["ending"],327020.707465,places=6)
        self.assertAlmostEqual(base["cash_effect"]["net_change"],829.36972,places=5)
        self.assertFalse(base["all_summary_checks_match"])
        self.assertLess(base["cash_effect"]["after_2pct"],0)
        self.assertGreater(base["cash_effect"]["after_1pct"],0)
        for case in ("base","cost_stress","missed_open"):
            for k in ("V58","V64B"):
                m = self.result[case][k]
                self.assertAlmostEqual(sum(m["net_by_asset"].values()),m["ending"]-100000,places=6)

    def test_causal_window(self):
        end = "2022-03-18"
        prices, ex, rates = deepcopy(self.data)
        for s in prices:
            prices[s] = {d:v for d,v in prices[s].items() if d<=end}
        rates = {d:v for d,v in rates.items() if d<=end}
        truncated,orders = replay.replay(replay.engine(),prices,ex,rates)
        prefix = [{k:v for k,v in r.items() if k!="case"} for r in self.daily
                  if r["case"]=="base" and r["day"]<=end]
        self.assertEqual(truncated,prefix)
        self.assertEqual(min(t["day"] for t in orders if t["symbol"]=="159985"),"2020-04-01")
        self.assertFalse(any(t["filled"] for t in orders if (t["symbol"], t["day"]) in replay.GAPS))
        nas = next(t for t in orders if t["symbol"]=="513100" and t["day"]==end)
        self.assertAlmostEqual(nas["target"],.1841304986)
        self.assertEqual(nas["filled"],-18800)

    def test_stress_isolated(self):
        self.assertEqual(replay.engine().SLIP,.0002)
        self.assertGreater(self.result["cost_stress"]["V58"]["cost"],self.result["base"]["V58"]["cost"])
        self.assertEqual([d["A_nav"] for d in self.daily if d["case"]=="base" and d["day"]<"2026-12-01"],
                         [d["A_nav"] for d in self.daily if d["case"]=="missed_open" and d["day"]<"2026-12-01"])


if __name__ == "__main__":
    unittest.main()
