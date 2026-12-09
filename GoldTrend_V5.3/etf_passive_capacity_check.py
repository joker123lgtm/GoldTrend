"""Compare once-only and staged near-full passive 513100 execution after a capacity hit."""

import argparse
import json
from pathlib import Path

import pandas as pd

import equal_exposure as exp
from etf_strategy_walkforward import Market, aggregate, simulate


def run(archive, registration, original_run, out):
    plan = json.loads(registration.read_text(encoding="utf-8"))
    bars_path = archive / "data/513100_daily_unadjusted.csv"
    calendar_path = archive / "data/518880_daily_unadjusted.csv"
    actions_path = archive / "quality/confirmed_corporate_actions.csv"
    dividend_path = archive / "quality/510300_cash_distributions_vendor_checked.csv"
    original_path = original_run / "standalone_daily.csv"
    bars = pd.read_csv(bars_path, parse_dates=["date"], index_col="date")
    calendar = pd.DatetimeIndex(pd.read_csv(calendar_path, parse_dates=["date"]).date)
    actions = pd.read_csv(actions_path, dtype={"symbol": str},
                          parse_dates=["record_or_conversion_date", "first_affected_trade_date"])
    dividends = pd.read_csv(dividend_path, dtype={"symbol": str})
    market = Market.load(bars, calendar, actions.loc[actions.symbol.eq("513100")],
                         dividends.loc[dividends.symbol.eq("513100")])
    original = pd.read_csv(original_path, dtype={"symbol": str}, parse_dates=["date", "signal_date"], low_memory=False)
    check = original.loc[original.symbol.eq("513100") & original.strategy.eq("HOLD")]
    frames = []
    for fold, bounds in plan["folds"].items():
        for scenario, settings in exp.SCENARIOS.items():
            buffer = market.uplift(plan["train_start"], bounds[0])
            for capital in (100_000, 20_000):
                for name, passive in (("HOLD_ONCE", True), ("HOLD_TARGET_100", False)):
                    daily = simulate(market, pd.Series(1., index=bars.index), bounds, settings, buffer,
                                     capital, passive=passive)
                    daily["trade_count"] = daily.filled.ne(0).astype(int)
                    if passive and capital == 100_000:
                        prior = check.loc[check.fold.eq(fold) & check.scenario.eq(scenario)]
                        pd.testing.assert_series_equal(prior.equity.reset_index(drop=True), daily.equity,
                                                       check_exact=False, rtol=1e-13)
                    frames.append(daily.assign(fold=fold, scenario=scenario, capital=capital, rule=name))
    ledger = pd.concat(frames, ignore_index=True)
    aggregate_metrics, fold_metrics = aggregate(ledger, ["scenario", "capital", "rule"])
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (("summary", aggregate_metrics), ("by_fold", fold_metrics), ("daily", ledger)):
        result.to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
    inputs = (registration, bars_path, calendar_path, actions_path, dividend_path, original_path,
              Path(__file__), Path(__file__).with_name("etf_strategy_walkforward.py"))
    exp.save_json(out / "manifest.json", {
        "purpose": "Diagnostic only. Check whether one capacity-limited initial order weakens the passive benchmark.",
        "inputs_and_code": [{"path": str(path.resolve()), "sha256": exp.hash_file(path)} for path in inputs],
    })
    print(aggregate_metrics.loc[aggregate_metrics.scenario.eq("base")].round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--registration", type=Path, required=True)
    parser.add_argument("--original-run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.registration, args.original_run, args.out)
