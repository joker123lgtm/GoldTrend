"""Audit five MA votes and test one pre-registered three-vote simplification."""

import argparse
from itertools import combinations
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import robustness_audit as uncertainty
import weekly_vol_walkforward as weekly

FULL = weekly.WEEKLY
THREE = "M_three_direct"
MATCHED = "M_three_exposure_matched"


def build_signals(bars, base, all_pairs, retained):
    existing = base.build_signals(bars)
    votes = existing[all_pairs].where(existing[all_pairs].notna().all(axis=1))
    vol, _ = weekly.weekly_volatility(existing["vol60"])
    multiplier = 0.12 / vol
    direct = votes.loc[:, retained].mean(axis=1) * multiplier
    targets = pd.DataFrame({
        FULL: (votes.mean(axis=1) * multiplier).clip(upper=1.0),
        THREE: direct.clip(upper=1.0),
        "three_pre_cap": direct,
    })
    for name in all_pairs:
        targets[name] = (votes[name] * multiplier).clip(upper=1.0)
    return votes, targets


def select_exposure(train_targets, train_market, stop, buffer):
    if train_market.dates[-1] >= pd.Timestamp(stop):
        raise ValueError("Exposure calibration includes validation dates")
    bounds = weekly.TRAIN_START, stop
    settings = exp.SCENARIOS["base"]
    baseline, _ = budget.simulate(train_market, train_targets[FULL], bounds, settings, buffer)
    reference = baseline.exposure.mean()
    rows = []
    for step in range(80, 121):
        k = step / 100
        desired = (train_targets["three_pre_cap"] * k).clip(upper=1.0)
        daily, _ = budget.simulate(train_market, desired, bounds, settings, buffer)
        actual = daily.exposure.mean()
        rows.append({"k": k, "G_train_exposure": reference, "mean_train_exposure": actual,
                     "absolute_gap": abs(actual - reference)})
    choice = min(rows, key=lambda row: (row["absolute_gap"], abs(round(100 * row["k"]) - 100), row["k"]))
    return choice, rows


def member_correlations(votes, ledger, names):
    rows = []
    for fold, (start, stop) in weekly.FOLDS.items():
        binary = votes.loc[(votes.index >= start) & (votes.index < stop), names]
        daily = ledger.loc[ledger.fold.eq(fold) & ledger.scenario.eq("base")]
        pnl = daily.pivot(index="date", columns="strategy", values="return")
        for left, right in combinations(names, 2):
            rows.append({
                "fold": fold, "left": left, "right": right,
                "vote_phi": binary[left].corr(binary[right]),
                "same_vote_fraction": binary[left].eq(binary[right]).mean(),
                "member_net_return_correlation": pnl[left].corr(pnl[right]),
            })
    return pd.DataFrame(rows)


def compare(ledger):
    rows = []
    for scenario, subset in ledger.groupby("scenario", sort=False):
        draws, periods = [], []
        rng = np.random.default_rng(uncertainty.SEED)
        for fold, data in subset.groupby("fold", sort=True):
            marks = data.pivot(index="date", columns="strategy", values="return")
            periods.append(marks[[FULL, THREE, MATCHED]].to_numpy())
            draws.append(uncertainty.block_indices(rng, len(marks)))
        for i, name in enumerate((THREE, MATCHED), start=1):
            point, distribution = uncertainty.compare(periods, 0, i, draws)
            low, high = np.quantile(distribution, [.025, .975], axis=0)
            for metric, delta, lo, hi in zip(uncertainty.STATISTICS, point, low, high):
                rows.append({"scenario": scenario, "strategy": name, "metric": metric,
                             "observed_delta": delta, "conditional_p025": lo, "conditional_p975": hi})
    return pd.DataFrame(rows)


def run(research, csv, gap_file, registration, knowledge_base, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base

    plan = json.loads(registration.read_text(encoding="utf-8"))
    members = [f"MA{short}_{long}" for short, long in base.PAIRS_V50]
    retained = [f"MA{short}_{long}" for short, long in plan["candidate"]["retained_pairs"]]
    if retained != [members[0], members[len(members) // 2], members[-1]]:
        raise ValueError("Registered three anchors do not match the original member list")
    buffers = json.loads(gap_file.read_text(encoding="utf-8"))
    data = base.load_bars(csv)
    bars = data.loc[data.index <= plan["scopes"]["cutoff"]]
    votes, signals = build_signals(bars, base, members, retained)
    market = exp.Market.from_bars(bars)
    frozen, grid = {}, []
    for fold, (start, _) in weekly.FOLDS.items():
        train = bars.loc[bars.index < start]
        prefix_votes, prefix = build_signals(train, base, members, retained)
        pd.testing.assert_frame_equal(prefix, signals.loc[train.index], check_exact=True)
        pd.testing.assert_frame_equal(prefix_votes, votes.loc[train.index], check_exact=True)
        buffer = buffers[fold]["q95_up_gap"]
        choice, trials = select_exposure(prefix, exp.Market.from_bars(train), start, buffer)
        frozen[fold] = {**choice, "last_training_date": train.index[-1].date().isoformat()}
        grid.extend({**trial, "fold": fold} for trial in trials)

    out.mkdir(parents=True, exist_ok=False)
    exp.save_json(out / "frozen_exposure.json", frozen)
    pd.DataFrame(grid).to_csv(out / "training_exposure_grid.csv", index=False)
    rows, ledgers = [], []
    for fold, bounds in weekly.FOLDS.items():
        buffer = buffers[fold]["q95_up_gap"]
        matched_target = (signals["three_pre_cap"] * frozen[fold]["k"]).clip(upper=1.0)
        for scenario, settings in exp.SCENARIOS.items():
            current = {FULL: signals[FULL], THREE: signals[THREE], MATCHED: matched_target}
            if scenario == "base":
                current.update({name: signals[name] for name in members})
            for name, desired in current.items():
                daily, orders = budget.simulate(market, desired, bounds, settings, buffer)
                key = {"fold": fold, "scenario": scenario, "strategy": name}
                returns = uncertainty.daily_returns(daily.equity.to_numpy())
                rows.append({**key, **budget.results_for(daily, orders),
                             "daily_skew": float(pd.Series(returns).skew())})
                ledgers.append(daily.assign(**key, **{"return": returns}))
    metrics = pd.DataFrame(rows)
    history = pd.concat(ledgers, ignore_index=True)
    pairs = member_correlations(votes, history, members)
    comparisons = compare(history)
    pairs.to_csv(out / "member_correlations.csv", index=False)
    metrics.to_csv(out / "metrics_by_fold.csv", index=False)
    history.to_csv(out / "daily_ledger.csv", index=False)
    comparisons.to_csv(out / "paired_intervals.csv", index=False)

    rows = []
    for (scenario, strategy), frame in history.groupby(["scenario", "strategy"], sort=False):
        by_fold = [part["return"].to_numpy()[None, :] for _, part in frame.groupby("fold", sort=True)]
        result = dict(zip(uncertainty.STATISTICS, uncertainty.statistics(by_fold)[0]))
        filtered = metrics.loc[metrics.strategy.eq(strategy) & metrics.scenario.eq(scenario)]
        rows.append({
            "scenario": scenario, "strategy": strategy, **result,
            "average_exposure": frame.exposure.mean(),
            "annual_turnover": 252 * (frame.traded_notional / frame.opening_equity).mean(),
            "trades": filtered.trade_count.sum(), "cost": filtered.total_cost.sum(),
        })
    summary = pd.DataFrame(rows)
    summary.to_csv(out / "summary.csv", index=False)
    files = (csv, gap_file, registration, knowledge_base, Path(__file__), Path(base.__file__),
             Path(budget.__file__), Path(weekly.__file__), Path(exp.__file__), Path(uncertainty.__file__))
    exp.save_json(out / "run_manifest.json", {
        "id": plan["id"], "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "plan": plan, "evaluated_bars_through": bars.index[-1].date().isoformat(),
        "evaluation_rows": len(metrics), "registered_candidates": 2, "diagnostic_members": len(members),
        "exposure_calibration_trials": len(grid),
        "inference": "Paired historical sensitivity only. Prior search family is not complete, so no DSR claim.",
    })
    print(summary.round(5).to_string(index=False))
    print(pairs[["vote_phi", "same_vote_fraction", "member_net_return_correlation"]].agg(["min", "median", "max"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("research", "csv", "gap-file", "registration", "knowledge-base", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    run(args.research, args.csv, args.gap_file, args.registration, args.knowledge_base, args.out)
