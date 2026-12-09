"""Signals behind the selected 518880 rules, with their original risk formulas."""

from pathlib import Path
import sys

import pandas as pd

import weekly_vol_walkforward as weekly


GOLD = "518880"
RULES = {
    ("V5.3/runs/trend_vote_ablation_20261208/metrics_by_fold.csv", "strategy=MA15_60"): "MA15_60_WEEKLY12",
    ("V5.2/results_v52/strategy_metrics.csv", "strategy=MA15_60"): "MA15_60",
    ("V5.2/results_v52/strategy_metrics.csv", "strategy=MA20_60_vol15"): "MA20_60_VOL15",
}


def reference(research: Path):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52
    return research_v52


def targets(bars, base):
    signals = base.build_signals(bars)
    volatility, _ = weekly.weekly_volatility(signals.vol60)
    # The five-vote ablation used a common 200-session warm-up for all member tests.
    vote = signals.MA15_60.where(bars.close.rolling(200).count().eq(200))
    return pd.DataFrame({"MA15_60_WEEKLY12": (vote * (.12 / volatility)).clip(upper=1.),
                         "MA15_60": signals.MA15_60, "MA20_60_VOL15": signals.MA20_60_vol15})

