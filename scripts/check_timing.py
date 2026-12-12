"""V5.5: compare joint loss protection schedules against the frozen V5.4 replay."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "GoldTrend_V5.3"))
from modules.research.v54 import continuous as c
from modules.strategies import gold_ma
import equal_exposure as exp
import etf_strategy_walkforward as etf
import weekly_vol_walkforward as weekly


def inputs(data, reference):
    manifest = json.loads((reference / "manifest.json").read_text(encoding="utf-8"))
    hashes = {f"{s}_daily_unadjusted.csv": exp.hash_file(data / f"{s}_daily_unadjusted.csv")
              for s in (c.G, c.N, "159934", "510300")}
    if hashes != manifest["data_sha256"]:
        raise ValueError("Market inputs differ from the V5.4 reference run")
    base = gold_ma.reference(c.PROJECT.parent / "references/v52")
    import research_v52_strategy_lab as lab
    markets = c.daily_data(data, base)
    _, _, targets, buffers, fit = c.configure(markets, base, lab)
    frozen = c.plan("v54_continuous_fit")
    if json.loads(json.dumps(fit)) != frozen:
        raise ValueError("V5.4 calibration mismatch")
    dynamic = pd.DataFrame({s: targets[s]["risk_budget"] for s in (c.G, c.N)})
    return markets, buffers, dynamic


def simulate(target, scenario, markets, buffers):
    parts = []
    for symbol in (c.G, c.N):
        market = markets[symbol]
        h = etf.simulate(market, target[symbol].reindex(market.bars.index), (c.START, c.STOP),
                         exp.SCENARIOS[scenario], buffers[symbol], exp.CAPITAL / 2)
        if not (h.signal_date < h.date).all() or h.cash.min() < -1e-6:
            raise ValueError(f"Invalid trade date or negative cash for {symbol}")
        h["trade_count"] = h.filled.ne(0).astype(int)
        parts.append(h)
    frame = etf.combine(*parts, exp.CAPITAL).set_index("date")
    for prefix, h in zip(("gold", "nasdaq"), parts):
        for col in ("planned", "filled", "status", "cash", "signal_date"):
            frame[f"{prefix}_{col}"] = h[col].to_numpy()
    np.testing.assert_allclose((1 + frame["return"]).cumprod() * exp.CAPITAL, frame.equity, atol=1e-6, rtol=0)
    return frame


def signals(shadow):
    """Use only the unprotected portfolio for indicators, including during protection."""
    sigma = shadow["return"].rolling(20).std() * np.sqrt(252)
    loss = (shadow.core_equity.pct_change(20) < 0) & (shadow.satellite_equity.pct_change(20) < 0)
    raw = (.10 / sigma).clip(upper=1.).where(loss & (sigma > .10), 1.)
    snapshot = weekly.weekly_volatility(raw)[0].fillna(1.)
    # Reset at the first close of a new week. Within a week only reductions are allowed.
    fast = pd.concat([snapshot, raw], axis=1).min(axis=1).groupby(raw.index.to_period("W-SUN")).cummin()
    return pd.DataFrame({"baseline": 1., "weekly": snapshot, "daily": raw, "fast_cut": fast})


def metrics(frame):
    m = etf.describe(frame)
    m["drawdown"] = m.pop("worst_fold_drawdown")
    m["cvar95_loss"] = -frame["return"].nsmallest(int(np.ceil(.05 * len(frame)))).mean()
    return m


def run(data, reference, out, weekly_check=None):
    if out.exists():
        raise FileExistsError(out)
    markets, buffers, dynamic = inputs(data, reference)
    old = pd.read_csv(weekly_check, index_col="date", parse_dates=["date"]) if weekly_check else None
    periods = [("full", "2018", "2026"), ("early", "2018", "2020"),
               ("middle", "2021", "2023"), ("recent", "2024", "2026")]
    rows, history = [], []
    for scenario in exp.SCENARIOS:
        shadow = simulate(dynamic, scenario, markets, buffers)
        stored = pd.read_csv(reference / f"returns_{scenario}.csv", index_col="date", parse_dates=["date"])
        pd.testing.assert_index_equal(shadow.index, stored.index, check_exact=True, exact=False)
        np.testing.assert_allclose(shadow["return"], stored.risk_budget, atol=1e-12, rtol=0)
        sig = signals(shadow)
        for end in ["2020-12-31", "2023-12-29", "2026-03-03", "2026-03-09"]:
            pd.testing.assert_frame_equal(signals(shadow.loc[:end]), sig.loc[:end], check_exact=True)
        for case, factor in sig.items():
            target = dynamic.mul(factor.reindex(dynamic.index).fillna(1.), axis=0)
            frame = shadow if case == "baseline" else simulate(target, scenario, markets, buffers)
            if case == "weekly" and old is not None:
                match = old.loc[old.scenario.eq(scenario)]
                pd.testing.assert_index_equal(frame.index, match.index, exact=False)
                np.testing.assert_allclose(frame["return"], match.candidate, atol=1e-12, rtol=0)
            for period, start, end in periods:
                rows.append(dict(scenario=scenario, rule=case, period=period,
                                 signal_days=int((factor.loc[start:end] < 1).sum()),
                                 **metrics(frame.loc[start:end])))
            history.append(frame.assign(scenario=scenario, rule=case, close_signal_factor=factor))
    stats = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=False)
    stats.to_csv(out / "metrics.csv", index=False)
    pd.concat(history).to_csv(out / "daily.csv", index_label="date")
    cols = ["scenario", "rule", "cagr", "drawdown", "sharpe", "cvar95_loss", "trades"]
    print(stats.loc[stats.period.eq("full"), cols].round(6).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True, help="Output directory from replay_score.py")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--weekly-check", type=Path, help="Optional original combined_risk_trial.csv")
    run(**vars(parser.parse_args()))
