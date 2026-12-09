"""Evaluate a joint volatility cap and choose allocations on three training metrics."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import allocation_sweep as sweep
import equal_exposure as exp
import etf_strategy_walkforward as etf
import robustness_audit as robust
import weekly_vol_walkforward as weekly


METRICS = ["cagr", "sharpe", "worst_fold_drawdown"]
ROBUST_SCENARIOS = ["base", "combined_stress"]
GOLD, NASDAQ = sweep.GOLD, sweep.NASDAQ
NASDAQ_BASE = "CORE50_MOM252_VOL15"


def risk_forecast(closes, weights, allocations, lookback):
    returns = closes.pct_change()
    covariance = pd.DataFrame({
        GOLD: returns[GOLD].rolling(lookback).var(),
        NASDAQ: returns[NASDAQ].rolling(lookback).var(),
        "cross": returns[GOLD].rolling(lookback).cov(returns[NASDAQ]),
    })
    snapshot = covariance.apply(lambda column: weekly.weekly_volatility(column)[0])
    forecasts = {}
    for allocation in allocations:
        fraction = allocation / 100
        g, n = (1 - fraction) * weights[GOLD], fraction * weights[NASDAQ]
        variance = g.pow(2) * snapshot[GOLD] + n.pow(2) * snapshot[NASDAQ] + 2 * g * n * snapshot.cross
        forecasts[allocation] = (variance.clip(lower=0) * exp.ANNUAL_SESSIONS).pow(.5)
    return pd.DataFrame(forecasts)


def calibrate(forecasts, weights, start, cutoff, quantile):
    train = forecasts.loc[(forecasts.index >= start) & (forecasts.index < cutoff)]
    if train.empty or train.isna().any().any():
        raise ValueError("Missing training forecast history")
    levels = train.quantile(quantile)
    scales = forecasts.rdiv(levels).clip(upper=1.)
    inputs = weights.loc[train.index]
    means = inputs.mean()
    if (means <= 0).any():
        raise ValueError("Cannot match an empty sleeve")
    fixed = {n: inputs.mul(scales.loc[train.index, n], axis=0).mean() / means for n in train.columns}
    return levels, scales, fixed


def configure(markets, defaults, forecasts, weights, start, cutoff, plan):
    levels, scales, fixed = calibrate(forecasts, weights, start, cutoff, plan["training_quantile"])
    cases = {}
    targets = {symbol: dict(defaults[symbol]) for symbol in (GOLD, NASDAQ)}
    for n in plan["nasdaq_weights_pct"]:
        controls = {
            "HOLD": ("G", "HOLD"), "LEGACY": ("G", NASDAQ_BASE),
            "PORTFOLIO_CAP": (f"CAP{n}", f"CAP{n}"), "NASDAQ_CAP": ("G", f"CAP{n}"),
            "PORTFOLIO_FIXED": (f"FIXED{n}", f"FIXED{n}"), "NASDAQ_FIXED": ("G", f"FIXED{n}"),
        }
        for symbol in (GOLD, NASDAQ):
            index = markets[symbol].bars.index
            targets[symbol][f"CAP{n}"] = (weights[symbol] * scales[n]).reindex(index)
            targets[symbol][f"FIXED{n}"] = (weights[symbol] * fixed[n][symbol]).reindex(index)
        for rule in plan["rules"]:
            gold, nasdaq = controls[rule]
            cases[n, rule] = ((GOLD, gold, 100 - n, False), (NASDAQ, nasdaq, n, False))
    buffers = {symbol: market.uplift(start, cutoff) for symbol, market in markets.items()}
    train_scales = scales.loc[(scales.index >= start) & (scales.index < cutoff)]
    calibration = [{"weight": n, "risk_limit": levels[n], "gold_fixed": fixed[n][GOLD],
                    "nasdaq_fixed": fixed[n][NASDAQ], "train_end_exclusive": cutoff,
                    "cut_days_in_train": int(train_scales[n].lt(1).sum())}
                   for n in plan["nasdaq_weights_pct"]]
    return cases, targets, buffers, calibration


def stat_rows(cases, markets, targets, bounds, scenarios, buffers):
    for name in scenarios:
        execution = exp.SCENARIOS[name]
        for (weight, rule), daily in sweep.sleeve_runs(cases, markets, targets, bounds, execution, buffers):
            labels = {"weight": weight, "rule": rule, "scenario": name}
            yield labels, daily


def worst_cases(stats):
    return (stats.loc[stats.scenario.isin(ROBUST_SCENARIOS)]
            .groupby(["weight", "rule"], sort=False)[METRICS].min().reset_index())


def pareto(frame):
    values = frame[METRICS].to_numpy()
    frontier = [not (np.all(values >= row, axis=1) & np.any(values > row, axis=1)).any() for row in values]
    return frame.assign(pareto=frontier)


def choose(training):
    ranked = worst_cases(training)
    for metric in METRICS:
        ranked[f"{metric}_rank"] = ranked[metric].rank(method="average", ascending=False)
    ranked["mean_rank"] = ranked[[f"{metric}_rank" for metric in METRICS]].mean(axis=1)
    best = ranked.sort_values(["mean_rank", "worst_fold_drawdown", "cagr"],
                              ascending=[True, False, False], kind="stable").iloc[0]
    return best, ranked


def paired(ledger):
    baselines = {"PORTFOLIO_CAP": ["LEGACY", "PORTFOLIO_FIXED"],
                 "NASDAQ_CAP": ["LEGACY", "NASDAQ_FIXED"]}
    rows = []
    for weight, section in ledger.loc[ledger.scenario.eq("base") & ledger.weight.gt(0)].groupby("weight"):
        parts = [part.pivot(index="date", columns="rule", values="return") for _, part in section.groupby("fold")]
        rng = np.random.default_rng(robust.SEED)
        draws = [robust.block_indices(rng, len(part)) for part in parts]
        for rule, controls in baselines.items():
            for control in controls:
                delta, distribution = robust.compare([part[[control, rule]].to_numpy() for part in parts], 0, 1, draws)
                low, high = np.quantile(distribution, [.025, .975], axis=0)
                rows.extend({"weight": weight, "rule": rule, "control": control, "metric": col,
                             "difference": d, "low": l, "high": h}
                            for col, d, l, h in zip(METRICS, delta, low, high))
    return pd.DataFrame(rows)


def run(archive, research, allocation, registration, prior_run, out):
    context = json.loads(allocation.read_text(encoding="utf-8"))
    plan = json.loads(registration.read_text(encoding="utf-8"))
    folds, start = context["folds"], context["training_start"]
    first, last = min(s for s, _ in folds.values()), max(e for _, e in folds.values())
    markets, defaults, sources = sweep.load(archive, research, last)
    dates = markets[GOLD].calendar
    closes = pd.DataFrame({symbol: markets[symbol].bars.signal_close.reindex(dates, method="ffill")
                           for symbol in (GOLD, NASDAQ)})
    weights = pd.DataFrame({GOLD: defaults[GOLD]["G"], NASDAQ: defaults[NASDAQ][NASDAQ_BASE].reindex(dates).ffill()})
    args = plan["nasdaq_weights_pct"], plan["lookback"]
    forecast = risk_forecast(closes, weights, *args)
    samples, full, training, calibrations, ranks, choices = [], [], [], [], [], []
    for fold, bounds in folds.items():
        stop, _ = bounds
        prefix = closes.index < stop
        pd.testing.assert_frame_equal(risk_forecast(closes.loc[prefix], weights.loc[prefix], *args),
                                      forecast.loc[prefix], check_exact=True)
        cases, targets, buffers, calibration = configure(markets, defaults, forecast, weights, start, stop, plan)
        calibrations.extend({"fold": fold, **row} for row in calibration)
        train = pd.DataFrame([{**key, **etf.describe(daily)} for key, daily in stat_rows(
            cases, markets, targets, (start, stop), ROBUST_SCENARIOS, buffers)])
        training.append(train.assign(fold=fold))
        chosen, ranked = choose(train)
        ranks.append(ranked.assign(fold=fold))
        choices.append({"fold": fold, "train_end_exclusive": stop, **chosen.to_dict()})
        for labels, daily in stat_rows(cases, markets, targets, bounds, exp.SCENARIOS, buffers):
            samples.append(daily.assign(fold=fold, **labels))
            if (labels["weight"], labels["rule"]) == (chosen.weight, chosen.rule):
                samples.append(daily.assign(fold=fold, weight=0, rule="TRAIN_RANKED", scenario=labels["scenario"],
                                            selected_weight=chosen.weight, selected_rule=chosen.rule))
    cases, targets, buffers, _ = configure(markets, defaults, forecast, weights, start, first, plan)
    for labels, daily in stat_rows(cases, markets, targets, (first, last), exp.SCENARIOS, buffers):
        full.append(daily.assign(fold="continuous", **labels))
    ledger = pd.concat(samples, ignore_index=True)
    continuous = pd.concat(full, ignore_index=True)
    dimensions = ["scenario", "weight", "rule"]
    summary, by_fold = etf.aggregate(ledger, dimensions)
    continuity, _ = etf.aggregate(continuous, dimensions)
    previous = pd.read_csv(prior_run / "continuous_summary.csv").set_index(dimensions)
    for row in continuity.loc[continuity.rule.isin(["HOLD", "LEGACY"])].itertuples():
        np.testing.assert_allclose([getattr(row, col) for col in METRICS],
                                   previous.loc[(row.scenario, row.weight, row.rule), METRICS], atol=1e-10)
    frontier = pd.concat([pareto(part).assign(comparison=scenario)
                          for scenario, part in continuity.groupby("scenario", sort=False)]
                         + [pareto(worst_cases(continuity)).assign(comparison="worst_of_base_and_stress")],
                         ignore_index=True)
    out.mkdir(parents=True, exist_ok=False)
    tables = {"summary": summary, "by_fold": by_fold, "continuous_summary": continuity, "frontier": frontier,
              "training_metrics": pd.concat(training, ignore_index=True), "training_ranks": pd.concat(ranks),
              "choices": pd.DataFrame(choices), "calibration": pd.DataFrame(calibrations),
              "paired_intervals": paired(ledger), "daily": ledger, "continuous_daily": continuous}
    for name, table in tables.items():
        table.to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
    sources += [allocation, registration, prior_run / "continuous_summary.csv", Path(__file__),
                *(Path(module.__file__) for module in (sweep, etf, exp, weekly, robust, sweep.orders, sweep.budget))]
    exp.save_json(out / "manifest.json", {"plan": plan, "folds": folds, "scenarios": exp.SCENARIOS,
                  "files": [{"path": str(path.resolve()), "sha256": exp.hash_file(path)} for path in sources]})
    for stats in (summary, continuity):
        print(stats.loc[stats.scenario.eq("base"), ["weight", "rule", *METRICS, "average_exposure", "total_cost"]]
              .round(5).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("archive", "research", "allocation", "registration", "prior-run", "out"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.research, args.allocation, args.registration, args.prior_run, args.out)
