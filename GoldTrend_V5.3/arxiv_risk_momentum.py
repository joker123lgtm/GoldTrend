"""Test downside risk and two-horizon momentum against unchanged ETF controls."""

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


def signals(price, plan):
    returns = price.pct_change()
    window = plan["risk_lookback"]
    volatility = returns.rolling(window).std() * np.sqrt(exp.ANNUAL_SESSIONS)
    downside = (2 * exp.ANNUAL_SESSIONS * returns.clip(upper=0).pow(2).rolling(window).mean()).pow(.5)
    scales = [(plan["risk_target"] / weekly.weekly_volatility(risk)[0]).clip(upper=1)
              for risk in (volatility, downside)]
    gates = [price.gt(price.shift(n)).astype(float).where(price.shift(n).notna())
             for n in plan["momentum_lookbacks"]]
    short, gate = gates
    dual = (short + gate) / 2
    return pd.DataFrame({"GATE": gate, "LEGACY": .5 + .5 * gate * scales[0],
                         "DOWNSIDE": .5 + .5 * gate * scales[1], "DUAL": .5 + .5 * dual * scales[0],
                         "DUAL_DOWNSIDE": .5 + .5 * dual * scales[1]})


def configured(markets, old_targets, signals, start, cutoff):
    train = signals.loc[(signals.index >= start) & (signals.index < cutoff)]
    active = train.GATE.sum()
    factor = (train.LEGACY.sub(.5).sum() / (.5 * active)) if active else 0.
    targets = dict(old_targets)
    nasdaq = {**old_targets[sweep.NASDAQ], **dict(signals.drop(columns="GATE"))}
    nasdaq["FIXED_EXPOSURE"] = .5 + .5 * factor * signals.GATE
    targets[sweep.NASDAQ] = nasdaq
    buffers = {symbol: market.uplift(start, cutoff) for symbol, market in markets.items()}
    return targets, buffers, factor


def search_choice(training, weight, candidates):
    group = training.loc[training.weight.eq(weight)].set_index("rule")
    base = group.loc["LEGACY"]
    eligible = group.loc[candidates].loc[lambda g: g.cagr.ge(base.cagr) & g.sharpe.ge(base.sharpe)
                                        & g.worst_fold_drawdown.ge(base.worst_fold_drawdown)]
    return eligible.cagr.idxmax() if not eligible.empty else "LEGACY"


def run(archive, research, allocation, registration, prior_run, out):
    plan = json.loads(registration.read_text(encoding="utf-8"))
    context = json.loads(allocation.read_text(encoding="utf-8"))
    folds, start = context["folds"], context["training_start"]
    close = max(end for _, end in folds.values())
    markets, defaults, inputs = sweep.load(archive, research, close)
    price = markets[sweep.NASDAQ].bars.signal_close
    weights = signals(price, plan)
    pd.testing.assert_series_equal(weights.LEGACY, defaults[sweep.NASDAQ]["CORE50_MOM252_VOL15"],
                                   check_names=False, atol=1e-12)
    cases = {(n, rule): ((sweep.GOLD, "G", 100 - n, False), (sweep.NASDAQ, rule, n, False))
             for n in plan["nasdaq_weights_pct"] for rule in (*plan["baselines"], *plan["candidates"])}
    ledgers, continuous, trains, selections = [], [], [], []
    for fold, bounds in folds.items():
        short_price = price.loc[price.index < bounds[0]]
        pd.testing.assert_frame_equal(signals(short_price, plan), weights.loc[short_price.index], check_exact=True)
        targets, buffers, factor = configured(markets, defaults, weights, start, bounds[0])
        train = pd.DataFrame([{"weight": n, "rule": rule, **etf.describe(daily)}
                              for (n, rule), daily in sweep.sleeve_runs(cases, markets, targets, (start, bounds[0]),
                                                                       exp.SCENARIOS["base"], buffers)])
        selected = {n: search_choice(train, n, plan["candidates"]) for n in plan["nasdaq_weights_pct"]}
        selections.extend({"fold": fold, "weight": n, "rule": rule, "trained_until_exclusive": bounds[0],
                           "fixed_exposure_factor": factor} for n, rule in selected.items())
        trains.append(train.assign(fold=fold))
        for scenario, execution in exp.SCENARIOS.items():
            for (n, rule), daily in sweep.sleeve_runs(cases, markets, targets, bounds, execution, buffers):
                common = {"weight": n, "fold": fold, "scenario": scenario, "executed_rule": rule}
                ledgers.append(daily.assign(**common, rule=rule))
                if rule == selected[n]:
                    ledgers.append(daily.assign(**common, rule="TRAIN_SELECTED"))
    first = min(bounds[0] for bounds in folds.values())
    targets, buffers, _ = configured(markets, defaults, weights, start, first)
    for scenario, execution in exp.SCENARIOS.items():
        for (n, rule), daily in sweep.sleeve_runs(cases, markets, targets, (first, close), execution, buffers):
            continuous.append(daily.assign(weight=n, rule=rule, scenario=scenario, fold="continuous"))
    ledger = pd.concat(ledgers, ignore_index=True)
    summary, fold_metrics = etf.aggregate(ledger, ["scenario", "weight", "rule"])
    full_ledger = pd.concat(continuous, ignore_index=True)
    full_summary, _ = etf.aggregate(full_ledger, ["scenario", "weight", "rule"])
    prior = pd.read_csv(prior_run / "summary.csv").set_index(["scenario", "strategy"])
    for row in summary.loc[summary.rule.isin(["LEGACY", "HOLD"])].itertuples():
        previous = f"G{100-row.weight}_NAS{row.weight}_{'VOL' if row.rule == 'LEGACY' else 'HOLD'}"
        columns = ["cagr", "sharpe", "worst_fold_drawdown", "total_cost"]
        np.testing.assert_allclose([getattr(row, col) for col in columns], prior.loc[(row.scenario, previous), columns], atol=1e-10)
    intervals = []
    base = ledger.loc[ledger.scenario.eq("base")]
    for weight, group in base.groupby("weight"):
        parts = [part.pivot(index="date", columns="rule", values="return") for _, part in group.groupby("fold")]
        rng = np.random.default_rng(robust.SEED)
        draws = [robust.block_indices(rng, len(part)) for part in parts]
        for rule in (*plan["candidates"], "FIXED_EXPOSURE", "TRAIN_SELECTED"):
            delta, dist = robust.compare([part[["LEGACY", rule]].to_numpy() for part in parts], 0, 1, draws)
            low, high = np.quantile(dist, [.025, .975], axis=0)
            intervals.extend({"weight": weight, "rule": rule, "metric": metric, "delta": d, "low": l, "high": h}
                             for metric, d, l, h in zip(robust.STATISTICS, delta, low, high))
    out.mkdir(parents=True, exist_ok=False)
    for name, table in {"summary": summary, "by_fold": fold_metrics, "training": pd.concat(trains),
                        "choices": pd.DataFrame(selections), "continuous_summary": full_summary,
                        "daily": ledger, "continuous_daily": full_ledger, "paired_intervals": pd.DataFrame(intervals)}.items():
        table.to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
    inputs += [allocation, registration, prior_run / "summary.csv", Path(__file__),
               *(Path(module.__file__) for module in (sweep, etf, exp, robust, weekly, sweep.budget, sweep.orders))]
    exp.save_json(out / "manifest.json", {"plan": plan, "folds": folds, "scenarios": exp.SCENARIOS,
                  "files": [{"path": str(path.resolve()), "sha256": exp.hash_file(path)} for path in inputs]})
    columns = ["weight", "rule", "cagr", "sharpe", "worst_fold_drawdown", "total_cost", "average_exposure"]
    for frame in (summary, full_summary):
        print(frame.loc[frame.scenario.eq("base"), columns].round(5).to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("archive", "research", "allocation", "registration", "prior-run", "out"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.research, args.allocation, args.registration, args.prior_run, args.out)
