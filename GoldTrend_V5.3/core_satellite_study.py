"""Replay funded core/satellite sleeves with individual whole-lot and cash constraints."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import preopen_risk_walkforward as preopen
import return_target_study as target
import weekly_vol_walkforward as weekly

PASSIVE = "P_buy_once_and_hold"
PORTFOLIOS = {
    "G100": (1.0, PASSIVE),
    "G90_P10": (0.9, PASSIVE),
    "G80_P20": (0.8, PASSIVE),
    "G80_K20": (0.8, target.HIGH_PARTICIPATION),
    "G70_P30": (0.7, PASSIVE),
    "P100": (0.0, PASSIVE),
}


def run_sleeve(market, weights, bounds, settings, buffer, capital, *, passive):
    dates = market.dates
    first, stop = dates.searchsorted(pd.to_datetime(list(bounds)))
    commission_rate, slip_rate, delay = settings
    values = weights.to_numpy()
    cash, shares = float(capital), 0
    rows = []
    for i in range(first, stop):
        desired = float(values[i - delay])
        planned, qty = 0, 0
        reference = float(market.closes[i - 1])
        price = float(market.opens[i])
        status = "no_order"
        # The buy-and-hold sleeve places no more orders after its first fill.
        if capital > 0 and not (passive and shares):
            order = preopen.plan_order(
                cash, shares, desired, reference, market.caps[i], commission_rate, slip_rate,
            )
            buy_limit = None
            if order.signed_shares > 0:
                order, _, buy_limit, _ = budget.reserve_buy(order, cash, commission_rate, slip_rate, buffer)
            planned = order.signed_shares
            status = preopen.opening_outcome(order, cash, price, commission_rate, slip_rate)
            if buy_limit is not None and price > buy_limit + 1e-9 and status != "price_limit_no_fill":
                status = "cash_limit_no_fill"
            qty = planned if status == "proxy_fill" else 0
        commission, slippage = preopen.charges(qty, price, commission_rate, slip_rate)
        cash -= qty * price + commission + slippage
        shares += qty
        if cash < -1e-6 or shares < 0 or shares % exp.LOT:
            raise RuntimeError("Sleeve exceeded its own cash or share limits")
        marked = shares * market.closes[i]
        rows.append((dates[i], dates[i - delay], cash + marked, marked, qty, planned, commission, slippage, status))
    return pd.DataFrame(rows, columns=[
        "date", "signal_date", "equity", "position_value", "filled_shares", "planned_shares",
        "commission", "slippage", "status",
    ])


def combine(core, satellite, market):
    if not core.date.equals(satellite.date):
        raise ValueError("Sleeve date indexes do not match")
    cap = market.caps[market.dates.get_indexer(core.date)]
    if ((core.planned_shares.abs() + satellite.planned_shares.abs()) > cap).any():
        raise ValueError("Combined pre-open quantities exceed the single ETF's shared capacity")
    equity = core.equity + satellite.equity
    returns = equity.to_numpy() / np.r_[exp.CAPITAL, equity.to_numpy()[:-1]] - 1
    return pd.DataFrame({
        "date": core.date, "return": returns, "equity": equity,
        "core_equity": core.equity, "satellite_equity": satellite.equity,
        "satellite_capital_share": satellite.equity / equity,
        "exposure": (core.position_value + satellite.position_value) / equity,
        "trade_count": core.filled_shares.ne(0).astype(int) + satellite.filled_shares.ne(0).astype(int),
        "total_cost": core.commission + core.slippage + satellite.commission + satellite.slippage,
    })


def correlations(core, satellite, core_capital):
    if core_capital == 0 or core_capital == exp.CAPITAL:
        return None
    c, s = core.equity.to_numpy(), satellite.equity.to_numpy()
    cr = c / np.r_[core_capital, c[:-1]] - 1
    sr = s / np.r_[exp.CAPITAL - core_capital, s[:-1]] - 1
    return float(np.corrcoef(cr, sr)[0, 1])


def run(research, csv, buffer_path, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    data = base.load_bars(csv)
    bars = data.loc[data.index < "2024-01-01"]
    market = exp.Market.from_bars(bars)
    core_weights = weekly.build_signals(bars, base, lab)[weekly.WEEKLY]
    targets = {PASSIVE: pd.Series(1.0, index=bars.index), target.HIGH_PARTICIPATION: target.signal(bars, base)}
    frozen = json.loads(buffer_path.read_text(encoding="utf-8"))
    parts, portfolios, fold_metrics = [], [], []
    for fold, bounds in weekly.FOLDS.items():
        buffer = frozen[fold]["q95_up_gap"]
        for scenario, settings in exp.SCENARIOS.items():
            for name, (core_share, strategy) in PORTFOLIOS.items():
                core_capital = round(exp.CAPITAL * core_share)
                sat_capital = exp.CAPITAL - core_capital
                core = run_sleeve(market, core_weights, bounds, settings, buffer, core_capital, passive=False)
                sat = run_sleeve(market, targets[strategy], bounds, settings, buffer, sat_capital, passive=strategy == PASSIVE)
                key = {"portfolio": name, "fold": fold, "scenario": scenario}
                part = combine(core, sat, market).assign(**key)
                portfolios.append(part)
                parts.extend((core.assign(**key, sleeve="core", initial_capital=core_capital),
                              sat.assign(**key, sleeve="satellite", initial_capital=sat_capital)))
                fold_metrics.append({
                    **key, **target.describe(part), "sleeve_daily_return_correlation": correlations(core, sat, core_capital),
                    "ending_satellite_weight": part.satellite_capital_share.iloc[-1],
                    "mean_exposure": part.exposure.mean(), "total_cost": part.total_cost.sum(),
                })
    ledgers = pd.concat(portfolios, ignore_index=True)
    rows = []
    for (scenario, portfolio), history in ledgers.groupby(["scenario", "portfolio"], sort=False):
        rows.append({
            "scenario": scenario, "portfolio": portfolio, **target.describe(history),
            "mean_exposure": history.exposure.mean(), "mean_satellite_weight": history.satellite_capital_share.mean(),
            "total_cost": history.total_cost.sum(), "trade_count": int(history.trade_count.sum()),
        })

    out.mkdir(parents=True, exist_ok=False)
    summary = pd.DataFrame(rows)
    summary.to_csv(out / "summary.csv", index=False)
    pd.DataFrame(fold_metrics).to_csv(out / "by_fold.csv", index=False)
    ledgers.to_csv(out / "portfolio_daily.csv", index=False)
    pd.concat(parts, ignore_index=True).to_csv(out / "sleeve_daily.csv", index=False)
    files = [csv, buffer_path, Path(__file__), Path(target.__file__), Path(weekly.__file__),
             Path(preopen.__file__), Path(budget.__file__), Path(exp.__file__), Path(base.__file__), Path(lab.__file__)]
    exp.save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "portfolios_initial_core_weight_and_satellite": PORTFOLIOS, "primary_allocation": "G80_P20 and G80_K20",
        "folds": weekly.FOLDS, "scenarios": exp.SCENARIOS, "starting_capital": exp.CAPITAL,
        "underlying": "Both sleeves hold only 518880 or cash. Neither sleeve can borrow from the other.",
        "policy": "Independent whole-lot sizing, minimum fees, cash gaps and buy limits. No transfer or"
                  " rebalance across sleeves; initial allocations are restored only on independent fold resets."
                  " Date-aligned portfolio drawdown uses the combined equity and is not a weighted drawdown.",
        "sample": "Previously inspected history through 2023 only. 90/10 and 70/30 are sensitivity, not selection.",
    })
    print(summary.round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--gap-file", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.research, args.csv, args.gap_file, args.out)
