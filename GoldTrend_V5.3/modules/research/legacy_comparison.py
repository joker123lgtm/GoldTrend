"""Compare legacy and current gold signals using the same V5.3 execution ledger."""

import json
from pathlib import Path

import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import weekly_vol_walkforward as weekly
from modules.strategies import gold_ma, legacy_signals


def run(research, legacy, buffers_path, out):
    if out.exists():
        raise FileExistsError(f"Choose a new output directory: {out}")
    base = gold_ma.reference(research)
    core = legacy_signals.CoreSwing(legacy)
    data_path = research / "518880_daily.csv"
    bars = base.load_bars(data_path)
    bars = bars.loc[bars.index < max(end for _, end in weekly.FOLDS.values())]
    buffers = json.loads(buffers_path.read_text(encoding="utf-8"))

    def evaluate_signals(history):
        return pd.concat([base.build_signals(history).V5_0_ensemble.rename("A_V5_0"),
                          core.targets(history), gold_ma.targets(history, base)], axis=1)

    targets = evaluate_signals(bars)
    market = exp.Market.from_bars(bars)
    rows = []
    for fold, bounds in weekly.FOLDS.items():
        prefix = bars.loc[bars.index < bounds[0]]
        pd.testing.assert_frame_equal(evaluate_signals(prefix), targets.loc[prefix.index], check_exact=True)
        for label, weights in targets.items():
            for name, scenario in exp.SCENARIOS.items():
                daily, orders = budget.simulate(market, weights, bounds, scenario, buffers[fold]["q95_up_gap"])
                assert (daily.signal_date < daily.date).all()
                stats = budget.results_for(daily, orders)
                stats["cagr_252"] = (1 + stats["net_return"]) ** (252 / stats["sessions"]) - 1
                rows.append({"strategy": label, "fold": fold, "scenario": name, **stats})
    metrics = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=False)
    metrics.to_csv(out / "metrics.csv", index=False, encoding="utf-8-sig")
    inputs = [data_path, buffers_path, *core.sources,
              *(Path(module.__file__) for module in (base, budget, exp, weekly, gold_ma, legacy_signals)),
              Path(__file__)]
    exp.save_json(out / "manifest.json", {"source_files": [{"path": str(path.resolve()), "sha256": exp.hash_file(path)}
                              for path in inputs], "folds": weekly.FOLDS, "scenarios": exp.SCENARIOS,
                     "execution": "V5.3 pre-open sizing, q95 cash reserve and band; original strategy signals"})
    latest = metrics.loc[metrics.fold.eq("2022-2023") & metrics.scenario.eq("base")]
    print(latest[["strategy", "cagr_252", "sharpe_rf0", "max_drawdown"]].round(5).to_string(index=False))

