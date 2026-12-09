"""Check risk-limit sensitivity without selecting another limit from validation."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import equal_exposure as exp
import etf_strategy_walkforward as etf
import portfolio_risk_balance as study


def run(archive, research, allocation, registration, main, out):
    plan = json.loads(registration.read_text(encoding="utf-8"))
    context = json.loads(allocation.read_text(encoding="utf-8"))
    folds = list(context["folds"].values())
    start, end = folds[0][0], folds[-1][1]
    markets, defaults, inputs = study.sweep.load(archive, research, end)
    dates = markets[study.GOLD].calendar
    closes = pd.DataFrame({symbol: markets[symbol].bars.signal_close.reindex(dates, method="ffill")
                           for symbol in (study.GOLD, study.NASDAQ)})
    targets = pd.DataFrame({study.GOLD: defaults[study.GOLD]["G"],
                            study.NASDAQ: defaults[study.NASDAQ][study.NASDAQ_BASE].reindex(dates).ffill()})
    risk = study.risk_forecast(closes, targets, plan["nasdaq_weights_pct"], plan["lookback"])
    previous = pd.read_csv(main / "continuous_summary.csv").set_index(["weight", "rule", "scenario"])
    rows = []
    for quantile in (.65, plan["training_quantile"], .85):
        setting = {**plan, "training_quantile": quantile, "rules": ["PORTFOLIO_CAP", "NASDAQ_CAP"]}
        cases, signals, buffers, cal = study.configure(markets, defaults, risk, targets,
                                                        context["training_start"], start, setting)
        limits = {item["weight"]: item["risk_limit"] for item in cal}
        for key, daily in study.stat_rows(cases, markets, signals, (start, end), study.ROBUST_SCENARIOS, buffers):
            stats = etf.describe(daily)
            identity = tuple(key[name] for name in ("weight", "rule", "scenario"))
            if quantile == plan["training_quantile"]:
                np.testing.assert_allclose([stats[name] for name in study.METRICS],
                                           previous.loc[identity, study.METRICS], atol=1e-12, rtol=1e-12)
            rows.append({**key, "train_quantile": quantile, "frozen_risk_limit": limits[key["weight"]], **stats})
    out.mkdir(parents=True, exist_ok=False)
    summary = pd.DataFrame(rows)
    summary.to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    inputs += [allocation, registration, main / "continuous_summary.csv", Path(__file__),
               Path(study.__file__), Path(study.sweep.__file__), Path(etf.__file__), Path(exp.__file__),
               Path(study.weekly.__file__), Path(study.sweep.orders.__file__), Path(study.sweep.budget.__file__)]
    exp.save_json(out / "manifest.json", {"purpose": "Sensitivity only. The primary quantile remains unchanged.",
                  "files": [{"path": str(file.resolve()), "sha256": exp.hash_file(file)} for file in inputs]})
    print(summary.loc[summary.rule.eq("NASDAQ_CAP") & summary.weight.eq(80),
                      ["train_quantile", "scenario", *study.METRICS]].round(6).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("archive", "research", "allocation", "registration", "main", "out"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.research, args.allocation, args.registration, args.main, args.out)
