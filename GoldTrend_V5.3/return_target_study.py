"""Test a higher-participation trend rule and quantify the cost of a 20% goal."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import exposure_tradeoff as tradeoff
import weekly_vol_walkforward as weekly

TARGET = 0.20
HIGH_PARTICIPATION = "K_majority_hold"
COMPARATORS = (tradeoff.CURRENT, tradeoff.MIXED, tradeoff.PASSIVE)
SCALE_FACTORS = (1.5, 2.0)
FINANCING_SCENARIOS = (0.0, 0.04, 0.06)


def high_participation(votes):
    """Enter at a majority; exit on zero or one vote; keep state at two votes."""
    change = pd.Series(np.nan, index=votes.index, dtype=float)
    change.loc[votes >= 0.6 - 1e-12] = 1.0
    change.loc[votes <= 0.2 + 1e-12] = 0.0
    return change.ffill().fillna(0.0).where(votes.notna())


def signal(bars, base):
    votes = base.build_signals(bars)["v50_votes"]
    votes = votes.where(bars.close.rolling(200).count().eq(200))
    return high_participation(votes)


def describe(daily):
    """Combine daily returns for growth/Sharpe, and retain separate fold drawdowns."""
    all_returns = daily["return"].to_numpy()
    if not np.isfinite(all_returns).all() or (all_returns <= -1).any():
        raise ValueError("Daily return at or below -100%; model would require liquidation")
    worst = []
    for _, fold in daily.groupby("fold", sort=False):
        wealth = np.r_[1, np.cumprod(1 + fold["return"].to_numpy())]
        worst.append((wealth / np.maximum.accumulate(wealth) - 1).min())
    sigma = all_returns.std(ddof=1)
    growth = np.expm1(np.log1p(all_returns).mean() * exp.ANNUAL_SESSIONS)
    return {
        "sessions": len(daily), "annualized_growth": growth,
        "shortfall_to_20": TARGET - growth, "reaches_20": bool(growth >= TARGET),
        "sharpe": all_returns.mean() / sigma * np.sqrt(exp.ANNUAL_SESSIONS) if sigma else None,
        "worst_drawdown": min(worst),
    }


def scaled_returns(frame, factor, annual_cost):
    """Mechanical exposure stress. It does not reconstruct a margin account."""
    overnight = (factor * frame["overnight_weight"] - 1).clip(lower=0)
    intraday = (factor * frame["intraday_weight"] - 1).clip(lower=0)
    funding = (overnight + intraday) / 2 * annual_cost / exp.ANNUAL_SESSIONS
    net = factor * frame["return"] - funding
    return frame.assign(scaled_return=net, financing_drag=funding)


def main(research, csv, existing, gap_file, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base

    bars = base.load_bars(csv)
    bars = bars.loc[bars.index < "2024-01-01"]
    targets = signal(bars, base)
    toy = high_participation(pd.Series([np.nan, .4, .6, .4, .2, .4, .8, 0]))
    np.testing.assert_allclose(toy, [np.nan, 0, 1, 1, 0, 0, 1, 0], equal_nan=True)
    for start, _ in weekly.FOLDS.values():
        truncated = bars.loc[bars.index < start]
        pd.testing.assert_series_equal(signal(truncated, base), targets.loc[truncated.index], check_exact=True)

    raw = pd.read_csv(existing, parse_dates=["date"])
    if set(raw.strategy) != set(COMPARATORS) or raw.date.max() != bars.index[-1]:
        raise ValueError("Missing or incompatible comparator results")
    buffers = json.loads(gap_file.read_text(encoding="utf-8"))
    market = exp.Market.from_bars(bars)
    frames, candidate_trades = [], []
    for fold, period in weekly.FOLDS.items():
        uplift = buffers[fold]["q95_up_gap"]
        for scenario, settings in exp.SCENARIOS.items():
            daily, orders = budget.simulate(market, targets, period, settings, uplift)
            key = {"strategy": HIGH_PARTICIPATION, "fold": fold, "scenario": scenario}
            frames.append(tradeoff.contributions(daily, bars).assign(
                **key, equity=daily.equity, exposure=daily.exposure,
            ))
            candidate_trades.append(orders.assign(**key))
    new = pd.concat(frames, ignore_index=True)
    ledgers = pd.concat([raw, new], ignore_index=True)
    summaries, fold_rows, sensitivity = [], [], []
    for (scenario, strategy), frame in ledgers.groupby(["scenario", "strategy"], sort=False):
        key = {"scenario": scenario, "strategy": strategy}
        summaries.append({**key, **describe(frame), "mean_exposure": frame.exposure.mean()})
        for fold, segment in frame.groupby("fold", sort=False):
            fold_rows.append({**key, "fold": fold, **describe(segment), "mean_exposure": segment.exposure.mean()})
        if scenario != "base":
            continue
        for factor in SCALE_FACTORS:
            for cost in FINANCING_SCENARIOS:
                result = scaled_returns(frame, factor, cost)
                aggregate = result.assign(**{"return": result.scaled_return})
                sensitivity.append({
                    **key, "exposure_scale": factor, "assumed_annual_financing": cost,
                    **describe(aggregate), "annualized_financing_drag": result.financing_drag.mean() * 252,
                })

    out.mkdir(parents=True, exist_ok=False)
    summary = pd.DataFrame(summaries)
    summary.to_csv(out / "unlevered_summary.csv", index=False)
    pd.DataFrame(fold_rows).to_csv(out / "unlevered_folds.csv", index=False)
    pd.DataFrame(sensitivity).to_csv(out / "exposure_scale_sensitivity.csv", index=False)
    new.to_csv(out / "candidate_daily.csv", index=False)
    pd.concat(candidate_trades, ignore_index=True).to_csv(out / "candidate_orders.csv", index=False)
    files = (csv, existing, gap_file, Path(__file__), Path(exp.__file__), Path(budget.__file__),
             Path(weekly.__file__), Path(tradeoff.__file__), Path(base.__file__))
    exp.save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "target": TARGET, "folds": weekly.FOLDS, "scenarios": exp.SCENARIOS,
        "final_evaluation_date": bars.index[-1].date().isoformat(),
        "unlevered_candidate": "Full target at 3-5 of 5 original MA votes, exit at 0-1, keep state at 2.",
        "sensitivity_assumptions": {
            "factors": SCALE_FACTORS, "annual_costs": FINANCING_SCENARIOS,
            "model": "Scale the recorded pre-cost/friction exposure and net P&L proportionally;"
                     " subtract funding on the average of overnight and intraday borrowed weights above 100%.",
            "limitations": "Hypothetical reset, rates are stress inputs not real quotes; no broker margin,"
                           " forced liquidation, borrowing availability, additional rebalancing costs or actual fills.",
        },
        "policy": "Acceptance target only; no search of thresholds or exposure multipliers to reach it.",
    })
    print(summary.loc[summary.scenario.eq("base")].round(5).to_string(index=False))
    print(pd.DataFrame(sensitivity).query("assumed_annual_financing == .04").round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--existing", type=Path, required=True)
    parser.add_argument("--gap-file", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    main(args.research, args.csv, args.existing, args.gap_file, args.out)
