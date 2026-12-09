"""Paired block bootstrap on frozen historical strategy ledgers."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import equal_exposure as exp

BENCHMARK = "A_V5_0"
CANDIDATES = ("C_V50_voltarget_12", "G_vol12_weekly", "H_vol12_fast_cut")
MODE = "q95_reserve"
BLOCK_SESSIONS = 20
REPLICATES = 4000
SEED = 5308
STATISTICS = ("annualized_growth", "sharpe", "worst_fold_drawdown")


def daily_returns(values):
    equity = np.r_[exp.CAPITAL, values]
    return equity[1:] / equity[:-1] - 1


def statistics(folds):
    combined = np.concatenate(folds, axis=1)
    growth = np.expm1(np.log1p(combined).mean(axis=1) * exp.ANNUAL_SESSIONS)
    sharpe = combined.mean(axis=1) / combined.std(axis=1, ddof=1) * np.sqrt(exp.ANNUAL_SESSIONS)
    worst = []
    for returns in folds:
        wealth = np.cumprod(np.pad(1 + returns, ((0, 0), (1, 0)), constant_values=1), axis=1)
        worst.append((wealth / np.maximum.accumulate(wealth, axis=1) - 1).min(axis=1))
    return np.column_stack((growth, sharpe, np.min(worst, axis=0)))


def block_indices(rng, size):
    if size < BLOCK_SESSIONS:
        raise ValueError("Fold too short for the fixed block length")
    blocks = (size + BLOCK_SESSIONS - 1) // BLOCK_SESSIONS
    start = rng.integers(0, size - BLOCK_SESSIONS + 1, size=(REPLICATES, blocks, 1))
    return (start + np.arange(BLOCK_SESSIONS)).reshape(REPLICATES, -1)[:, :size]


def compare(groups, baseline_column, candidate_column, draws):
    baseline = [fold[:, baseline_column] for fold in groups]
    candidate = [fold[:, candidate_column] for fold in groups]
    point = statistics([fold[None, :] for fold in candidate])[0] - statistics(
        [fold[None, :] for fold in baseline]
    )[0]
    distribution = statistics([fold[draw] for fold, draw in zip(candidate, draws)]) - statistics(
        [fold[draw] for fold, draw in zip(baseline, draws)]
    )
    return point, distribution


def audit(ledger_path, out):
    ledger = pd.read_csv(ledger_path, parse_dates=["date"])
    work = ledger.loc[ledger["mode"].eq(MODE)]
    strategies = (BENCHMARK, *CANDIDATES)
    rng = np.random.default_rng(SEED)
    columns, fold_rows, exclude_rows = [], [], []
    for scenario, case in work.groupby("scenario", sort=False):
        groups, labels = [], []
        for fold, frame in case.groupby("fold", sort=True):
            marks = frame.pivot(index="date", columns="strategy", values="equity").loc[:, list(strategies)]
            if marks.isna().any().any() or (marks <= 0).any().any():
                raise ValueError(f"Missing or invalid equity for {scenario}, {fold}")
            groups.append(np.column_stack([daily_returns(marks[name].to_numpy()) for name in strategies]))
            labels.append(fold)
        if len(groups) != 3:
            raise ValueError("Expected three non-overlapping historical folds")
        draws = [block_indices(rng, len(fold)) for fold in groups]
        for candidate_col, name in enumerate(CANDIDATES, start=1):
            point, distribution = compare(groups, 0, candidate_col, draws)
            low, high = np.quantile(distribution, [0.025, 0.975], axis=0)
            for i, stat in enumerate(STATISTICS):
                columns.append({
                    "strategy": name, "benchmark": BENCHMARK, "scenario": scenario, "statistic": stat,
                    "observed_delta": point[i], "conditional_p025": low[i], "conditional_p975": high[i],
                })
            for label, fold in zip(labels, groups):
                gap = statistics([fold[None, :, candidate_col]])[0] - statistics([fold[None, :, 0]])[0]
                fold_rows.append({"strategy": name, "scenario": scenario, "fold": label,
                                  **dict(zip(STATISTICS, gap))})
            for removed in labels:
                subset = [fold for label, fold in zip(labels, groups) if label != removed]
                gap = statistics([fold[None, :, candidate_col] for fold in subset])[0] - statistics(
                    [fold[None, :, 0] for fold in subset]
                )[0]
                exclude_rows.append({"strategy": name, "scenario": scenario, "omitted_fold": removed,
                                     **dict(zip(STATISTICS, gap))})
    out.mkdir(parents=True, exist_ok=False)
    summary = pd.DataFrame(columns)
    summary.to_csv(out / "paired_intervals.csv", index=False)
    pd.DataFrame(fold_rows).to_csv(out / "fold_deltas.csv", index=False)
    pd.DataFrame(exclude_rows).to_csv(out / "leave_one_fold_out.csv", index=False)
    exp.save_json(out / "run_manifest.json", {
        "ledger": str(ledger_path.resolve()), "ledger_sha256": exp.hash_file(ledger_path),
        "code_sha256": exp.hash_file(Path(__file__)), "benchmark": BENCHMARK, "mode": MODE,
        "block_sessions": BLOCK_SESSIONS, "replicates": REPLICATES, "seed": SEED,
        "resampling": "Identical contiguous blocks for both strategies within each fold, then combine"
                      " for annualized growth/Sharpe. Drawdown compares the worst within-fold value.",
        "interpretation": "Descriptive 95% ranges conditional on previously inspected folds."
                          " Strategy choice was not randomized; no multiple-selection correction."
                          " No retuning or evidence from data since 2024.",
    })
    print(summary.loc[summary.scenario.eq("base")].round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    audit(args.ledger, args.out)
