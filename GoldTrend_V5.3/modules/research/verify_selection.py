"""Replay the selected strategy signals under one funded opening execution model."""

import json

import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import weekly_vol_walkforward as weekly
from modules.strategies import gold_ma


def replay(selection_path, research, buffers_path, output):
    selection = json.loads(selection_path.read_text(encoding="utf-8"))["selected"]
    named = [(gold_ma.RULES[(r["source"], r["key"])], r) for r in selection]
    base = gold_ma.reference(research)
    source = research / "518880_daily.csv"
    bars = base.load_bars(source)
    bars = bars.loc[bars.index < "2024-01-01"]
    signals = gold_ma.targets(bars, base)
    buffers = json.loads(buffers_path.read_text(encoding="utf-8"))
    market = exp.Market.from_bars(bars)
    rows = []
    for fold, bounds in weekly.FOLDS.items():
        prefix = bars.loc[bars.index < bounds[0]]
        pd.testing.assert_frame_equal(gold_ma.targets(prefix, base), signals.loc[prefix.index], check_exact=True)
        for code, item in named:
            for scenario, settings in exp.SCENARIOS.items():
                daily, orders = budget.simulate(market, signals[code], bounds, settings, buffers[fold]["q95_up_gap"])
                assert (daily.signal_date < daily.date).all()
                rows.append({"rank": item["rank"], "strategy": code, "fold": fold, "scenario": scenario,
                             **budget.results_for(daily, orders)})
    output.mkdir(parents=True, exist_ok=False)
    data = pd.DataFrame(rows)
    data.to_csv(output / "metrics.csv", encoding="utf-8-sig", index=False)
    exp.save_json(output / "manifest.json", {"inputs": {str(path.resolve()): exp.hash_file(path)
                  for path in (source, selection_path, buffers_path)}})
    print(data.loc[data.fold.eq("2022-2023") & data.scenario.eq("base"),
                   ["strategy", "net_return", "sessions", "sharpe_rf0", "max_drawdown"]].to_string(index=False))

