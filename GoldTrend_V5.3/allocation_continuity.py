"""Replay the registered fixed allocations without resetting capital at fold boundaries."""

import argparse
import json
from pathlib import Path

import pandas as pd

import allocation_sweep as sweep
import equal_exposure as exp
import etf_strategy_walkforward as etf


def run(archive, research, registration, out):
    plan = json.loads(registration.read_text(encoding="utf-8"))
    folds = list(plan["folds"].values())
    bounds = min(begin for begin, _ in folds), max(end for _, end in folds)
    markets, targets, inputs = sweep.load(archive, research, bounds[1])
    buffers = {symbol: market.uplift(plan["training_start"], bounds[0]) for symbol, market in markets.items()}
    grid, controls = sweep.allocations(plan)
    results, frames = [], []
    for scenario, execution in exp.SCENARIOS.items():
        cases = dict(sweep.sleeve_runs({**grid, **controls}, markets, targets, bounds, execution, buffers))
        for nas_weight in plan["annual_rebalance_controls_nasdaq_weights"]:
            for annual, label in ((False, "INITIAL"), (True, "ANNUAL")):
                name = f"PASSIVE_G{100 - nas_weight}_NAS{nas_weight}_{label}"
                cases[name] = sweep.passive_rebalance(markets, bounds, execution, buffers, nas_weight, annual)
        for name, daily in cases.items():
            results.append({"scenario": scenario, "strategy": name, **etf.describe(daily),
                            "final_equity": daily.equity.iloc[-1]})
            frames.append(daily.assign(scenario=scenario, strategy=name))
    summary = pd.DataFrame(results).rename(columns={"worst_fold_drawdown": "continuous_drawdown"})
    out.mkdir(parents=True, exist_ok=False)
    summary.to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    pd.concat(frames, ignore_index=True).to_csv(out / "daily.csv", index=False, encoding="utf-8-sig")
    inputs += [registration, Path(__file__), Path(sweep.__file__), Path(etf.__file__), Path(exp.__file__),
               Path(sweep.budget.__file__), Path(sweep.orders.__file__), Path(sweep.etf.weekly.__file__)]
    exp.save_json(out / "manifest.json", {"bounds": bounds, "funding": exp.CAPITAL,
                  "files": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in inputs]})
    print(summary.loc[summary.scenario.eq("base"), ["strategy", "cagr", "sharpe", "continuous_drawdown"]]
          .round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("archive", "research", "registration", "out"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.research, args.registration, args.out)
