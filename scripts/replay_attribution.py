"""Read-only 2018–2026 diagnostic replay. No runner, account update, or live feed."""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "local_audit"
APP = ROOT.parents[1] / "GoldTrend_PaperPair" / "app"
SOURCE = ROOT / "docs/v70/independent.csv"
SYMBOLS = ("518880", "513100", "510880", "159985", "511260", "511360")
ANCHOR, END = "2017-12-29", "2026-12-11"
VINTAGE = "2026-12-14T11:20:00+08:00"
SPLIT = "2022-01-13"
GAPS = {("513100", SPLIT), ("511260", "2018-08-17")}
CAPITAL = 100_000
YEAR = 365.2425
FROZEN = {
    "model.py": "587494b58cedf5f40212ad44854773d8e6f831d9790d336c395ffee1943da76f",
    "cash_rule.py": "cd77f242a4dbfdc3f779385d783d0e3dd5d3b6125a86f235bc2d9a3cfa9c4aa2",
    "supplement.json": "fe1afbbfcc0dbc3a4b8f74758676ef3d39ab570288989900a098624a26d53eb9",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def engine(stress=False):
    """Load only the checked arithmetic files, into fresh module namespaces."""
    for name, expected in FROZEN.items():
        require(sha(APP / name) == expected, f"Frozen engine changed: {name}")

    def module(name):
        spec = importlib.util.spec_from_file_location(name, APP / (name + ".py"))
        obj = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(obj)
        return obj

    old = sys.modules.get("cash_rule")
    bytecode_policy = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        sys.modules["cash_rule"] = module("cash_rule")
        model = module("model")
    finally:
        sys.dont_write_bytecode = bytecode_policy
        if old is None:
            sys.modules.pop("cash_rule", None)
        else:
            sys.modules["cash_rule"] = old
    require(tuple(model.S) == SYMBOLS and model.CAPITAL == CAPITAL, "Unexpected accounts")
    if stress:
        model.FEE, model.SLIP = .0003, .001
    return model


def inputs(db):
    # Pin the first archived vintage. Later vendor revisions must not move this benchmark.
    series = {s: {} for s in SYMBOLS}
    for s, day, op, close, qty in db.execute("""
        SELECT symbol,t,o,c,shares FROM quotes WHERE provider='tencent'
        AND t BETWEEN '2016-01-01' AND ? AND received<=?
        ORDER BY t, symbol""", (END, VINTAGE)):
        if s not in series:
            continue
        require(day not in series[s] and min(op, close, qty) > 0, f"Review {s} {day}")
        series[s][day] = (op, close, qty)
    days = list(series[SYMBOLS[0]])
    require(days[-1] == END and ANCHOR in days and sum(d > ANCHOR for d in days) == 2170,
            "Gold calendar mismatch")
    for s, prices in series.items():
        require(prices and set(prices) <= set(days), f"Calendar conflict for {s}")
        gaps = {(s, d) for d in days if d >= min(prices) and d not in prices}
        require(gaps == {g for g in GAPS if g[0] == s}, f"Investigate gaps for {s}: {gaps}")

    rates, ex, splits = {}, defaultdict(dict), set()
    for s, day, kind, detail in db.execute("""
        SELECT symbol,day,kind,detail FROM events WHERE day BETWEEN '2017-01-01' AND ?
        AND received<=? AND kind IN ('fed_table','dividend','split')
        ORDER BY day,symbol""", (END, VINTAGE)):
        data = json.loads(detail)
        if kind == "fed_table":
            require(day not in rates, f"Duplicate rate {day}")
            rates[day] = int(data[0]) - int(data[1])
        elif s in SYMBOLS and kind == "dividend" and day > ANCHOR:
            require(day in series[s] and s not in ex[day], f"Review ex-date {s} {day}")
            ex[day][s] = dict(amount=float(data["distribution_cny_per_unit"]), pay=data["payable_date"])
        elif s in SYMBOLS and kind == "split":
            splits.add((s, day, float(data["new_units_per_old"])))
    require(splits == {("513100", SPLIT, 5.)} and len(rates) == 31
            and sum(map(len, ex.values())) == 14, "Missing or changed event history")
    return series, dict(ex), rates


def session(day, series, history):
    # Before listing the inert value is never tradable. On a gap carry only the mark.
    row = []
    for j, s in enumerate(SYMBOLS):
        if day in series[s]:
            row.append(series[s][day])
        else:
            last = history[-1][2][j] if history else 1.0
            row.append((last, last, 0))
    return [day, *map(list, zip(*row))]


def planning_window(history, observations):
    window = history[-340:]
    require(window and len(window) >= 270, "Not enough warmup")
    # The deployed engine assumes all funds are mature. Before 63 real observations
    # gate the min-volume limit, so neither an order nor a reserve can be made.
    if observations[3] < 63 or observations[5] < 63:
        last = window[-1]
        window[-1] = [*last[:3], last[3].copy()]
        for j in (3, 5):
            if observations[j] < 63:
                window[-1][3][j] = 0
    return window


def convert_nasdaq(state, window):
    # Execute no split-day trades. Convert after valuing the session; preserve NAV.
    for a in (state["A"], state["B"]):
        a["q"][1] *= 5
    state["shadow"][1]["q"] *= 5
    for bar in window:
        bar[1][1] /= 5
        bar[2][1] /= 5
        bar[3][1] *= 5


def check(value, expected, label):
    require(math.isclose(value, expected, rel_tol=0, abs_tol=1e-6),
            f"{label}: {value} vs {expected}")


def reconcile(prev, account, old_close, bar, plan, key, commission, slip):
    """Independently verify the inventory, cash, receivables, and marked P&L."""
    day, opens, close, volumes = bar
    old_nav, old_cash, held, receivable = prev
    deals = {s: (want, qty, px, cost) for s, want, qty, px, cost in account["deals"]}
    require(len(deals) == len(account["deals"]), f"Duplicate order {day}")
    cash, divs, costs = old_cash + account["paid"], 0., 0.
    pnl, orders = {}, []
    for j, s in enumerate(SYMBOLS):
        wanted, qty, px, cost = deals.get(s, (0, 0, opens[j], 0.))
        require(wanted == plan[key][j] and qty in (0, wanted) and (not qty or volumes[j] > 0)
                and held[j] + qty == account["q"][j], f"Bad inventory {day} {key} {s}")
        check(px, opens[j], f"Price {day} {s}")
        notional = abs(qty) * px
        expected_cost = max(5., commission * notional) + slip * notional if qty else 0.
        check(cost, expected_cost, f"Fee {day} {s}")
        ex = held[j] * plan["ex"].get(s, {}).get("amount", 0.)
        net = held[j] * (close[j] - old_close[j]) + qty * (close[j] - px) + ex - cost
        pnl[s] = net
        cash -= qty * px + cost
        costs += cost
        divs += ex
        if wanted:
            orders.append(dict(day=day, account=key, symbol=s, requested=wanted, filled=qty,
                               open_proxy=px, cost=cost, signal_day=plan["source"],
                               target=plan["signal"]["target"][j] if j < 2 else None))
    check(cash, account["cash"], f"Cash {day}")
    check(costs, account["fee"], f"Fees {day}")
    check(divs, account["ex"], f"Dividend {day}")
    check(receivable + divs - account["paid"], sum(x[1] for x in account["due"]), f"Due {day}")
    check(sum(pnl.values()), account["nav"] - old_nav, f"Unexplained P&L {day}")
    return pnl, orders


def replay(model, series, ex, rates, end=END, blocked=frozenset()):
    state = model.initial()
    history, daily, trades = [], [], []
    observations = Counter()
    for day in series["518880"]:
        if day > end:
            break
        bar = session(day, series, history)
        if day > ANCHOR:
            prev_day = history[-1][0]
            plan = model.planned(planning_window(history, observations), state,
                                 {d: v for d, v in rates.items() if d <= prev_day},
                                 day[:7] != prev_day[:7], ex.get(day))
            require(plan["source"] == prev_day < day, "Lookahead")
            prev = {k: (a["nav"], a["cash"], a["q"].copy(), sum(v for _, v in a["due"]))
                    for k, a in state.items() if k in ("A", "B")}
            # A missed opening changes fills, never the observed close or future ADV.
            execution = [*bar[:3], [0 if (s, day) in blocked else v
                                    for s, v in zip(SYMBOLS, bar[3])]]
            model.settle(state, plan, execution)
            row = dict(day=day, constrained=plan["constrained"])
            for k in ("A", "B"):
                a = state[k]
                pnl, orders = reconcile(prev[k], a, history[-1][2], execution, plan, k,
                                        model.FEE, model.SLIP)
                trades.extend(orders)
                row.update({k+"_nav": a["nav"], k+"_cash": a["cash"], k+"_fee": a["fee"],
                            k+"_div": a["ex"], k+"_due": sum(v for _, v in a["due"])})
                row.update({k+"_pnl_"+s: p for s, p in pnl.items()})
            if day == SPLIT:
                convert_nasdaq(state, history[-340:] + [bar])
            for k in ("A", "B"):
                row.update({k+"_q_"+s: q for s, q in zip(SYMBOLS, state[k]["q"])})
            daily.append(row)
        for j, v in enumerate(bar[3]):
            observations[j] += int(v > 0)
        history.append(bar)
    return daily, trades


def elapsed(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def metrics(daily, trades, k):
    high, peak_day, mdd, longest = CAPITAL, ANCHOR, 0., 0
    in_drawdown = False
    by_year = {}
    for r in daily:
        value = r[k+"_nav"]
        day = r["day"]
        by_year[day[:4]] = value
        mdd = min(mdd, value / high - 1)
        if value < high or in_drawdown:
            longest = max(longest, elapsed(peak_day, day))
        in_drawdown = value < high
        if value >= high:
            high, peak_day = value, day
    year_returns = {}
    prior = CAPITAL
    for year, ending in by_year.items():
        year_returns["return_"+year] = ending / prior - 1
        prior = ending
    positions = {s: math.fsum(r[k+"_pnl_"+s] for r in daily) for s in SYMBOLS}
    check(sum(positions.values()), prior - CAPITAL, "Cumulative attribution")
    return dict(days=len(daily), ending=prior,
                cagr=(prior / CAPITAL)**(YEAR / elapsed(ANCHOR, daily[-1]["day"])) - 1,
                mdd=mdd, max_underwater=longest, trades=sum(1 for t in trades if t["account"]==k and t["filled"]),
                cost=math.fsum(r[k+"_fee"] for r in daily),
                dividends=math.fsum(r[k+"_div"] for r in daily),
                net_by_asset=positions, **year_returns)


def cash_effect(daily, trades, a, b):
    """Idle cash comparison on original gross principal, no compounding or reinvestment."""
    previous, balance, exposure = ANCHOR, 0., 0.
    for t in trades:
        if t["account"] != "B" or t["symbol"] != "511360" or not t["filled"]:
            continue
        exposure += balance * elapsed(previous, t["day"]) / YEAR
        previous = t["day"]
        balance = max(0, t["filled"]) * t["open_proxy"]
    exposure += balance * elapsed(previous, daily[-1]["day"]) / YEAR
    delta = b["ending"] - a["ending"]
    short = b["net_by_asset"]["511360"]
    other = sum(b["net_by_asset"][s]-a["net_by_asset"][s] for s in SYMBOLS[:-1])
    check(short + other, delta, "Short credit and core displacement")
    return dict(net_change=delta, cagr_change=b["cagr"]-a["cagr"], short_net=short,
                other_net_change=other, constrained_days=sum(r["constrained"] for r in daily),
                invested_yuan_years=exposure, break_even_simple_rate=delta/exposure if exposure else None,
                after_1pct=delta-.01*exposure, after_2pct=delta-.02*exposure)


def compare(actual, reference):
    rows = []
    for key in ("days","trades","cost","dividends","ending","cagr","mdd","max_underwater",
                *(k for k in actual if k.startswith("return_"))):
        expected = float(reference[key])
        tol = .005 if key in ("cost","dividends","ending") else 1e-9
        rows.append(dict(metric=key, archived=expected, replay=actual[key],
                         delta=actual[key]-expected, matches=abs(actual[key]-expected) <= tol))
    return rows


def anchor_checks(trades):
    # Independent checkpoints quoted by V5.9.1 and the historical PaperPair notes.
    sell = next((t for t in trades if t["account"] == "A" and t["symbol"] == "513100"
                 and t["day"] == "2022-03-18"), None)
    observed = [
        ("20220318_NAS_target_pct", 18.41, round(sell["target"] * 100, 2) if sell else None),
        ("20220318_NAS_signed_qty", -19100, sell["filled"] if sell else 0),
        ("20240102_onward_pair_fills", 308, sum(1 for t in trades if t["day"] >= "2024-01-02" and t["filled"])),
    ]
    return [dict(metric=k, archived=a, replay=b, delta=b-a if b is not None else None,
                 matches=(a == b)) for k, a, b in observed]


def write_csv(path, rows):
    with path.open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def opening_evidence(db):
    # Latest diagnostics are separate from the pinned replay inputs.
    require(db.execute("SELECT 1 FROM sqlite_master WHERE name='opening_coverage'").fetchone(),
            "Update research views with scripts/audit_store.py first")
    cur = db.cursor()
    cur.row_factory = sqlite3.Row
    return {(r["symbol"], r["day"]): dict(r) for r in cur.execute(
        "SELECT * FROM opening_coverage WHERE day<=? ORDER BY symbol,day", (END,))}


def annotate(orders, quotes):
    for t in orders:
        evidence = quotes.get((t["symbol"], t["day"]), {})
        t["first_slot"] = evidence.get("first_slot")
        t["first_volume"] = evidence.get("first_volume")
        status = evidence.get("status", "outside_window")
        if not t["filled"]:
            status = "unfilled"
        elif status == "proxy_only":
            if abs(t["open_proxy"] - evidence["first_open"]) > .000500001:
                status = "opening_price_gap"
            elif abs(t["filled"]) > evidence["first_volume"]:
                status = "volume_exceeded"
        t["evidence"] = status


def run():
    with closing(sqlite3.connect((STORE/"goldtrend.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        data = inputs(db)
        evidence = opening_evidence(db)
        ref_hash = db.execute("SELECT hash FROM frozen WHERE name LIKE '%/docs/v70/independent.csv'").fetchone()
        require(ref_hash and sha(SOURCE) == ref_hash[0], "Reference summary changed")
    with SOURCE.open(encoding="utf-8-sig") as f:
        published = {r["strategy"]: r for r in csv.DictReader(f)}
    # Stress scenario: no execution in sessions with a delayed first bar.
    # This is not a rule selected according to realized performance.
    delayed = {key for key, row in evidence.items() if row["status"] in ("halt_review","late_open_review")}
    result = {"archive": sha(SOURCE), "engine": FROZEN, "as_of": END, "vintage": VINTAGE,
              "missed_sessions": sorted(delayed),
              "opening_digest": hashlib.sha256(json.dumps(list(evidence.values()),sort_keys=True).encode()).hexdigest(),
              "origin": "historical_reconstruction_not_forward",
              "input_digest": hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()}
    all_daily, all_orders, comparisons = [], [], []
    for case in ("base","cost_stress","missed_open"):
        model = engine(stress=(case == "cost_stress"))
        daily, trades = replay(model,*data,blocked=delayed if case == "missed_open" else ())
        annotate(trades, evidence)
        a, b = (metrics(daily,trades,k) for k in ("A","B"))
        delta = cash_effect(daily,trades,a,b)
        result[case] = {"V58":a, "V64B":b, "cash_effect":delta,
                        "commission":model.FEE, "min_fee":5, "slippage":model.SLIP,
                        "V58_evidence":dict(Counter(t["evidence"] for t in trades if t["account"]=="A"))}
        if case != "missed_open":
            diffs = compare(a, published[case+"_core"])
            result[case]["all_summary_checks_match"] = all(d["matches"] for d in diffs)
            comparisons.extend(dict(case=case, **d) for d in diffs)
        if case == "base":
            comparisons.extend(dict(case="checkpoints", **d) for d in anchor_checks(trades))
        all_daily.extend(dict(case=case, **r) for r in daily)
        all_orders.extend(dict(case=case, **r) for r in trades)
    result["code"] = sha(Path(__file__))
    result["archive_discrepancies"] = [f"{r['case']}/{r['metric']}" for r in comparisons if not r["matches"]]
    result["schema"] = sha(Path(__file__).with_name("audit_schema.sql"))
    return result, all_daily, all_orders, comparisons


def main():
    import argparse
    from datetime import datetime, timezone

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-match", action="store_true",
                        help="Exit 2 after writing the diagnosis if archived metrics differ")
    args = parser.parse_args()
    result, daily, orders, comparison = run()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    out = STORE / "attribution" / stamp
    out.mkdir(parents=True)
    for key, rows in (("daily",daily),("orders",orders),("comparison",comparison)):
        write_csv(out / (key+".csv"), rows)
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf8")
    print("Historical reconstruction only:", out)
    for case in ("base","cost_stress","missed_open"):
        a, b = result[case]["V58"], result[case]["V64B"]
        print(f"{case}: V5.8 {a['ending']:.2f} ({a['cagr']:.4%})  V6.4B {b['ending']:.2f} ({b['cagr']:.4%})")
    for case in ("base","cost_stress"):
        print(case, "archive check:", "MATCH" if result[case]["all_summary_checks_match"] else "MISMATCH")
    if result["archive_discrepancies"]:
        print("Do not use this run as a verified baseline. Inspect comparison.csv.")
        if args.require_match:
            raise SystemExit(2)


if __name__ == "__main__":
    main()
