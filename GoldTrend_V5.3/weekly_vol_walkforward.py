"""Compare weekly volatility updates with daily updates on chronological folds."""

import argparse
from pathlib import Path
import platform
import sys

import numpy as np
import pandas as pd

import equal_exposure as exp

FOLDS = {
    "2018-2019": ("2018-01-01", "2020-01-01"),
    "2020-2021": ("2020-01-01", "2022-01-01"),
    "2022-2023": exp.PERIODS["validation"],
}
TRAIN_START = "2015-01-01"
DAILY = "C_V50_voltarget_12"
WEEKLY = "G_vol12_weekly"
FIXED = "E_votes_fixed_scale"
STRATEGIES = ("A_V5_0", DAILY, WEEKLY, FIXED)
METRICS = ("cagr", "max_drawdown", "sharpe_rf0", "annual_turnover", "total_cost",
           "commission", "slippage", "trade_count", "minimum_fee_orders", "average_exposure")


def weekly_volatility(daily_vol):
    dates = daily_vol.index.to_series()
    weeks = dates.dt.to_period("W-SUN")
    # At the first observed close in a new week, use the previous completed bar.
    new_week = weeks.ne(weeks.shift())
    source_date = dates.shift().where(new_week).ffill()
    snapshot = daily_vol.reindex(source_date)
    snapshot.index = daily_vol.index
    return snapshot, source_date


def build_signals(bars, base, lab):
    targets = exp.build_targets(bars, base, lab)
    daily_vol = base.build_signals(bars)["vol60"]
    weekly_vol, source = weekly_volatility(daily_vol)
    targets[WEEKLY] = (targets["votes"] * (0.12 / weekly_vol)).clip(upper=1)
    targets["weekly_volatility"] = weekly_vol
    targets["weekly_vol_source_date"] = source
    return targets


def fit_fixed(bars, end, base, lab):
    if bars.empty or bars.index[-1] >= pd.Timestamp(end):
        raise ValueError(f"Training bars must end before {end}")
    market = exp.Market.from_bars(bars)
    targets = exp.build_targets(bars, base, lab)
    bounds = (TRAIN_START, end)
    setup = exp.SCENARIOS["base"]
    reference = exp.simulate(market, targets[DAILY], bounds, setup, ledger=False)
    candidates = []
    for i in range(101):
        k = i / 100
        actual = exp.simulate(market, targets["votes"] * k, bounds, setup, ledger=False)
        candidates.append({
            "k": k, "train_exposure": actual, "target_train_exposure": reference,
            "absolute_gap": abs(actual - reference),
        })
    chosen = min(candidates, key=lambda row: (row["absolute_gap"], -row["k"]))
    return chosen, candidates


def check_weekly_timing(bars, base, lab, signals):
    # Deliberate holiday gaps and a year boundary. Midweek changes cannot move the snapshot.
    dates = pd.to_datetime(["2023-12-28", "2023-12-29", "2024-01-03",
                            "2024-01-05", "2024-01-16", "2024-01-18"])
    vol, src = weekly_volatility(pd.Series([0.1, 0.2, 0.3, 0.4, 0.5, 0.6], index=dates))
    np.testing.assert_allclose(vol, [np.nan, np.nan, 0.2, 0.2, 0.4, 0.4], equal_nan=True)
    pd.testing.assert_index_equal(pd.DatetimeIndex(src.dropna()), dates[[1, 1, 3, 3]])
    prior = signals.weekly_vol_source_date.dropna()
    if not (prior.to_numpy() < prior.index.to_numpy()).all():
        raise ValueError("Weekly volatility contains an uncompleted observation")
    for start, _ in FOLDS.values():
        prefix = bars.loc[bars.index < start]
        shortened = build_signals(prefix, base, lab)
        pd.testing.assert_frame_equal(shortened, signals.loc[prefix.index], check_exact=True)


def comparisons(metrics):
    rows = []
    for (fold, scenario), case in metrics.groupby(["fold", "scenario"], sort=False):
        indexed = case.set_index("strategy")
        for candidate, control in ((WEEKLY, DAILY), (DAILY, FIXED)):
            changes = {m: indexed.at[candidate, m] - indexed.at[control, m] for m in METRICS}
            rows.append({
                "fold": fold, "scenario": scenario, "candidate": candidate, "control": control,
                "within_exposure_tolerance": abs(changes["average_exposure"]) <= exp.EXPOSURE_TOLERANCE,
                **{f"delta_{m}": value for m, value in changes.items()},
            })
    return pd.DataFrame(rows)


def run(research, csv, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    data = base.load_bars(csv)
    # Do not compute new signals or metrics on the already inspected 2024+ interval.
    bars = data.loc[data.index < FOLDS["2022-2023"][1]]
    grid, frozen = [], {}
    for fold, (start, _) in FOLDS.items():
        train = bars.loc[bars.index < start]
        chosen, candidates = fit_fixed(train, start, base, lab)
        frozen[fold] = {**chosen, "last_input": train.index[-1].date().isoformat()}
        grid.extend({"fold": fold, **row} for row in candidates)
    out.mkdir(parents=True, exist_ok=False)
    exp.save_json(out / "frozen_calibration.json", frozen)
    pd.DataFrame(grid).to_csv(out / "training_grid.csv", index=False)

    targets = build_signals(bars, base, lab)
    check_weekly_timing(bars, base, lab, targets)
    targets.to_csv(out / "close_signals.csv", index_label="signal_date")
    market = exp.Market.from_bars(bars)
    rows, ledgers, trades = [], [], []
    for fold, bounds in FOLDS.items():
        fixed_target = targets["votes"] * frozen[fold]["k"]
        for scenario, settings in exp.SCENARIOS.items():
            for strategy in STRATEGIES:
                target = fixed_target if strategy == FIXED else targets[strategy]
                daily, fills, diagnostics = exp.simulate(market, target, bounds, settings)
                labels = {"fold": fold, "scenario": scenario, "strategy": strategy}
                rows.append({
                    **labels, **exp.summarize(daily, fills, diagnostics),
                    "minimum_fee_orders": int(fills.commission.eq(exp.MIN_FEE).sum()),
                })
                ledgers.append(daily.assign(**labels))
                trades.append(fills.assign(**labels))
    metrics = pd.DataFrame(rows)
    metrics.to_csv(out / "metrics.csv", index=False)
    comparisons(metrics).to_csv(out / "comparisons.csv", index=False)
    pd.concat(ledgers, ignore_index=True).to_csv(out / "daily_ledger.csv", index=False)
    pd.concat(trades, ignore_index=True).to_csv(out / "trades.csv", index=False)
    files = [csv, Path(__file__), Path(exp.__file__), Path(base.__file__), Path(lab.__file__)]
    exp.save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "used_input_rows": len(bars),
        "last_input_date": bars.index[-1].date().isoformat(),
        "folds_start_inclusive_end_exclusive": FOLDS,
        "training_start": TRAIN_START,
        "calibration": "On bars before each evaluation fold only. E k=0..1 step .01 to minimize"
                       " C versus E realized exposure gap; ties use larger k.",
        "strategies": {
            "A_V5_0": "Original StrategyLab v2 benchmark",
            DAILY: "Original StrategyLab v2 12% target with daily vol60",
            WEEKLY: "Daily votes and previous observed week's last available vol60,"
                    " refreshed at the first observed close of each calendar week.",
            FIXED: "Daily pure votes times fold-specific frozen k",
        },
        "scenarios_fee_slippage_delay": exp.SCENARIOS,
        "capital": exp.CAPITAL, "minimum_fee": exp.MIN_FEE, "lot_size": exp.LOT,
        "adv_sessions": exp.ADV_SESSIONS, "max_participation": exp.PARTICIPATION,
        "rebalance_band": exp.BAND, "price_limit_proxy": exp.PRICE_LIMIT,
        "exposure_tolerance": exp.EXPOSURE_TOLERANCE,
        "decision_rule": "Look for lower turnover, order count and cost without lower net Sharpe"
                         " or deeper drawdown, with an absolute exposure gap of at most 1 pp."
                         " Look for consistency across folds and cost/delay scenarios.",
        "timing_checks": "Holiday gap and new year fixture; evaluated weekly source precedes signal date;"
                         " full vs truncated inputs yield identical historical signal prefixes.",
        "limitations": "Historical walk-forward within previously studied dates. Each fold starts at"
                       " cash. No data from 2024 onward contributes to signals, calibration, or metrics.",
    })
    columns = ["fold", "strategy", "sharpe_rf0", "max_drawdown", "trade_count", "total_cost", "average_exposure"]
    print(metrics.loc[metrics.scenario.eq("base"), columns].round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.research, args.csv, args.out)
