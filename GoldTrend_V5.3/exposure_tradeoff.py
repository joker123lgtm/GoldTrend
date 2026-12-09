"""Diagnose return capture and compare one fixed core allocation with passive holding."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import preopen_risk_walkforward as preopen
import weekly_vol_walkforward as weekly

CORE = 0.50
CURRENT = weekly.WEEKLY
MIXED = "J_core50_plus_weekly"
PASSIVE = "P_buy_once_and_hold"


def buy_and_hold(market, bounds, settings, buffer):
    dates = market.dates
    first, stop = dates.searchsorted(pd.to_datetime(list(bounds)))
    fee_rate, slip_rate, delay = settings
    cash, shares = float(exp.CAPITAL), 0
    rows = []
    for i in range(first, stop):
        price = float(market.opens[i])
        open_equity = cash + shares * price
        qty = 0
        if shares == 0:
            order = preopen.plan_order(cash, shares, 1.0, float(market.closes[i-1]),
                                       market.caps[i], fee_rate, slip_rate)
            if order.signed_shares > 0:
                order, _, limit, _ = budget.reserve_buy(order, cash, fee_rate, slip_rate, buffer)
                status = preopen.opening_outcome(order, cash, price, fee_rate, slip_rate)
                if status == "proxy_fill" and limit is not None and price <= limit + 1e-9:
                    qty = order.signed_shares
        commission, slippage = preopen.charges(qty, price, fee_rate, slip_rate)
        cash -= qty * price + commission + slippage
        shares += qty
        marked = shares * market.closes[i]
        equity = cash + marked
        rows.append((dates[i], dates[i-delay], open_equity, equity, marked / equity, cash,
                     shares, qty * price, commission, slippage))
    return pd.DataFrame(rows, columns=[
        "date", "signal_date", "opening_equity", "equity", "exposure", "cash", "shares",
        "traded_notional", "commission", "slippage",
    ])


def contributions(daily, bars):
    aligned = bars.reindex(daily.date)
    prior_close = bars.close.shift(1).reindex(daily.date).to_numpy()
    shares = daily.shares.to_numpy()
    previous_equity = np.r_[exp.CAPITAL, daily.equity.to_numpy()[:-1]]
    overnight_weight = np.r_[0, shares[:-1]] * prior_close / previous_equity
    intraday_weight = shares * aligned.open.to_numpy() / previous_equity
    overnight_move = aligned.open.to_numpy() / prior_close - 1
    intraday_move = aligned.close.to_numpy() / aligned.open.to_numpy() - 1
    costs = (daily.commission.to_numpy() + daily.slippage.to_numpy()) / previous_equity
    r = daily.equity.to_numpy() / previous_equity - 1
    np.testing.assert_allclose(
        r, overnight_weight * overnight_move + intraday_weight * intraday_move - costs,
        rtol=1e-10, atol=1e-13,
    )
    return pd.DataFrame({
        "date": daily.date, "return": r, "overnight_weight": overnight_weight,
        "intraday_weight": intraday_weight, "overnight_move": overnight_move,
        "intraday_move": intraday_move, "cost_drag": costs,
    })


def attribute(candidate, reference):
    if not candidate.date.reset_index(drop=True).equals(reference.date.reset_index(drop=True)):
        raise ValueError("Unaligned benchmark dates")
    f = exp.ANNUAL_SESSIONS
    weights = candidate[["overnight_weight", "intraday_weight"]].to_numpy() - reference[
        ["overnight_weight", "intraday_weight"]
    ].to_numpy()
    market = reference[["overnight_move", "intraday_move"]].to_numpy()
    exposure = (weights.mean(axis=0) * market.mean(axis=0)).sum() * f
    gross = (weights * market).sum(axis=1).mean() * f
    costs = (reference.cost_drag.mean() - candidate.cost_drag.mean()) * f
    delta = (candidate["return"].mean() - reference["return"].mean()) * f
    np.testing.assert_allclose(delta, gross + costs, atol=1e-12)
    return {"annualized_arithmetic_gap": delta, "average_exposure_effect": exposure,
            "exposure_timing_covariance": gross - exposure, "cost_effect": costs}


def run(research, csv, previous_run, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    state = previous_run / "frozen_gap_buffer.json"
    buffers = json.loads(state.read_text(encoding="utf-8"))
    source = base.load_bars(csv)
    bars = source.loc[source.index < "2024-01-01"]
    weights = preopen.build_targets(bars, base, lab)[CURRENT]
    market = exp.Market.from_bars(bars)
    rows, time_series = [], []
    for fold, bounds in weekly.FOLDS.items():
        uplift = buffers[fold]["q95_up_gap"]
        for scenario, settings in exp.SCENARIOS.items():
            daily = {PASSIVE: buy_and_hold(market, bounds, settings, uplift)}
            for key, target in ((CURRENT, weights), (MIXED, CORE + (1 - CORE) * weights)):
                daily[key], _ = budget.simulate(market, target, bounds, settings, uplift)
            for key, series in daily.items():
                trades = series.loc[series.traded_notional.gt(0)]
                stats = exp.summarize(series, trades, {})
                rows.append({"fold": fold, "scenario": scenario, "strategy": key, **stats})
                time_series.append(contributions(series, bars).assign(
                    fold=fold, scenario=scenario, strategy=key, equity=series.equity, exposure=series.exposure,
                ))

    ledgers = pd.concat(time_series, ignore_index=True)
    metrics = pd.DataFrame(rows)
    totals, effects = [], []
    for scenario, items in ledgers.groupby("scenario", sort=False):
        passive = items.loc[items.strategy.eq(PASSIVE)].reset_index(drop=True)
        for strategy, frame in items.groupby("strategy", sort=False):
            returns = frame["return"].to_numpy()
            folds = metrics.loc[metrics.scenario.eq(scenario) & metrics.strategy.eq(strategy)]
            totals.append({
                "scenario": scenario, "strategy": strategy,
                "annualized_growth": np.expm1(np.log1p(returns).mean() * exp.ANNUAL_SESSIONS),
                "sharpe": returns.mean() / returns.std(ddof=1) * np.sqrt(exp.ANNUAL_SESSIONS),
                "worst_drawdown": folds.max_drawdown.min(),
                "daily_average_exposure": frame.exposure.mean(), "total_cost": folds.total_cost.sum(),
            })
            if strategy != PASSIVE:
                effects.append({"scenario": scenario, "strategy": strategy,
                                **attribute(frame.reset_index(drop=True), passive)})

    out.mkdir(parents=True, exist_ok=False)
    summary = pd.DataFrame(totals)
    summary.to_csv(out / "summary.csv", index=False)
    metrics.to_csv(out / "fold_metrics.csv", index=False)
    pd.DataFrame(effects).to_csv(out / "attribution.csv", index=False)
    ledgers.to_csv(out / "daily_returns.csv", index=False)
    files = (csv, state, Path(__file__), Path(budget.__file__), Path(exp.__file__), Path(preopen.__file__),
             Path(weekly.__file__), Path(base.__file__), Path(lab.__file__))
    exp.save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "folds": weekly.FOLDS, "scenarios": exp.SCENARIOS, "last_evaluation_date": bars.index[-1].date().isoformat(),
        "candidate": "50% fixed target core + 50% of the unchanged weekly strategy. One rule, no parameter grid.",
        "passive": "First feasible pre-open buy at maximum feasible size, then hold until marking at fold end.",
        "attribution": "Daily net-return gap decomposes into mean exposure weighted by mean market move,"
                       " covariance of exposure and realized market move, and fee/slippage drag."
                       " This is annualized arithmetic attribution, not a decomposition of geometric growth.",
        "limits": "Previously inspected historical folds, same simulated frictions, no forward data or promotion.",
    })
    print(summary.round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--budget-run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.research, args.csv, args.budget_run, args.out)
