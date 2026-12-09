"""Verify a completed V5.3 run against its inputs and StrategyLab v2."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import equal_exposure as exp


def verify(run_dir):
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    sources = manifest["inputs_and_code"]
    for item in sources:
        if exp.hash_file(Path(item["path"])) != item["sha256"]:
            raise ValueError(f"Input or code has changed: {item['path']}")

    root = Path(sources[2]["path"]).parent
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    bars = base.load_bars(Path(sources[0]["path"]))
    metrics = pd.read_csv(run_dir / "metrics.csv")
    ledger = pd.read_csv(run_dir / "daily_ledger.csv", parse_dates=["date", "signal_date"])
    fills = pd.read_csv(run_dir / "trades.csv", parse_dates=["date", "signal_date"])
    reference = pd.read_csv(root / "strategy_lab_v2/strategy_metrics.csv")
    reference = reference.loc[reference.scenario.eq("base")].replace({
        "V5_0_ensemble": "A_V5_0",
        "V50_voltarget_12": "C_V50_voltarget_12",
        "V50_voltarget_15": "D_V50_voltarget_15",
        "historical_holdout_exploratory": "historical_exploratory",
    })
    parity = metrics.merge(reference, on=["period", "scenario", "strategy"], suffixes=("", "_reference"))
    assert len(parity) == 9
    for key in ["cagr", "max_drawdown", "sharpe_rf0", "total_cost", "average_exposure", "trade_count"]:
        np.testing.assert_allclose(parity[key], parity[key + "_reference"], atol=1e-12, rtol=1e-12)

    for scenario, rows in ledger.groupby("scenario"):
        fee, slip, delay = exp.SCENARIOS[scenario]
        elapsed = bars.index.get_indexer(rows.date) - bars.index.get_indexer(rows.signal_date)
        np.testing.assert_array_equal(elapsed, delay)
        orders = fills.loc[fills.scenario.eq(scenario)]
        assert orders.signed_shares.abs().le(orders.adv_capacity_shares).all()
        np.testing.assert_allclose(orders.commission, np.maximum(exp.MIN_FEE, orders.notional * fee))
        np.testing.assert_allclose(orders.slippage, orders.notional * slip)
    assert (fills.commission == exp.MIN_FEE).any() and (fills.commission > exp.MIN_FEE).any()
    assert ledger.cash.ge(-1e-6).all() and ledger.shares.mod(exp.LOT).eq(0).all()
    caps = np.floor(bars.volume.shift(1).rolling(exp.ADV_SESSIONS).mean() * exp.PARTICIPATION) * exp.LOT
    np.testing.assert_array_equal(ledger.adv_capacity_shares, caps.reindex(ledger.date))

    cutoff = exp.PERIODS["train"][1]
    changed = bars.copy()
    changed.loc[changed.index >= cutoff, ["open", "close", "volume"]] *= 7
    chosen, _ = exp.calibrate(changed.loc[changed.index < cutoff], base, lab)
    saved = json.loads((run_dir / "calibration.json").read_text(encoding="utf-8"))
    assert chosen == saved["frozen"]
    try:
        exp.calibrate(changed, base, lab)
    except ValueError:
        pass
    else:
        raise AssertionError("Calibration accepted validation data")
    targets = exp.build_targets(bars, base, lab)
    for boundary in ("2021-12-31", "2023-12-29"):
        pd.testing.assert_frame_equal(
            exp.build_targets(bars.loc[:boundary], base, lab), targets.loc[:boundary],
        )

    period, settings = exp.PERIODS["validation"], exp.SCENARIOS["base"]
    name = "C_V50_voltarget_12"
    _, original, _ = exp.simulate(exp.Market.from_bars(bars), targets[name], period, settings)
    day = original.iloc[0].date
    changed = bars.copy()
    changed.loc[day, "volume"] = 0
    changed.loc[day, ["close", "high", "low"]] *= 1.1
    changed_target = exp.build_targets(changed, base, lab)[name]
    _, new, _ = exp.simulate(exp.Market.from_bars(changed), changed_target, period, settings)
    pd.testing.assert_frame_equal(
        original.loc[original.date.eq(day)].reset_index(drop=True),
        new.loc[new.date.eq(day)].reset_index(drop=True),
    )
    print("PASS: 9 StrategyLab v2 baselines, fill timing, ADV, fees, cash and lot constraints,")
    print("      training isolation, signal prefix invariance, and opening information cutoff.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    verify(parser.parse_args().run_dir)
