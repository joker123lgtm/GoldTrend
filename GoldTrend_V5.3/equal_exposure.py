"""GoldTrend V5.3: compare dynamic scaling with frozen fixed scaling."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import platform
import sys

import numpy as np
import pandas as pd

CAPITAL = 100_000
MIN_FEE = 5
LOT = 100
BAND = 0.05
ADV_SESSIONS = 20
PARTICIPATION = 0.01
PRICE_LIMIT = 0.10
ANNUAL_SESSIONS = 252
VOL_SMOOTHING = 5
EXPOSURE_TOLERANCE = 0.01
PERIODS = {
    "train": ("2015-01-01", "2022-01-01"),
    "validation": ("2022-01-01", "2024-01-01"),
    "historical_exploratory": ("2024-01-01", "2026-12-09"),
}
SCENARIOS = {
    "base": (0.00015, 0.0002, 1),
    "cost_stress": (0.00030, 0.0010, 1),
    "delay_2": (0.00015, 0.0002, 2),
    "combined_stress": (0.00030, 0.0010, 2),
}
STRATEGIES = {
    "A_V5_0": "Original StrategyLab v2 V5.0: votes * min(1, 0.15 / vol60)",
    "B_V5_0_fixed_scale": "A multiplied by a fixed factor calibrated to C on train",
    "C_V50_voltarget_12": "Original StrategyLab v2: min(1, votes * 0.12 / vol60)",
    "D_V50_voltarget_15": "Original StrategyLab v2: min(1, votes * 0.15 / vol60)",
    "E_votes_fixed_scale": "Pure votes multiplied by a fixed factor calibrated to C on train",
    "F_vol12_smooth5": "C with trailing 5-session mean of the 60-session volatility estimate",
}


def build_targets(bars, base, lab):
    original = lab.add_candidates(bars)
    signals = base.build_signals(bars)
    votes = signals["v50_votes"].where(original["V5_0_ensemble"].notna())
    volatility = signals["vol60"].rolling(VOL_SMOOTHING).mean()
    smoothed = (votes * (0.12 / volatility)).clip(upper=1.0)
    return pd.DataFrame({
        "A_V5_0": original["V5_0_ensemble"],
        "C_V50_voltarget_12": original["V50_voltarget_12"],
        "D_V50_voltarget_15": original["V50_voltarget_15"],
        "F_vol12_smooth5": smoothed,
        "votes": votes,
    })


@dataclass(frozen=True)
class Market:
    dates: pd.DatetimeIndex
    opens: np.ndarray
    closes: np.ndarray
    caps: np.ndarray

    @classmethod
    def from_bars(cls, bars):
        adv_lots = bars.volume.shift(1).rolling(ADV_SESSIONS).mean().fillna(0)
        caps = np.floor(adv_lots.to_numpy() * LOT * PARTICIPATION / LOT) * LOT
        return cls(bars.index, bars.open.to_numpy(), bars.close.to_numpy(), caps.astype(int))


def simulate(market, target, period, scenario, *, ledger=True):
    dates = market.dates
    opens, closes, caps = market.opens, market.closes, market.caps
    values = target.to_numpy()
    first, stop = dates.searchsorted(pd.to_datetime(list(period)))
    fee_rate, slippage_rate, delay = scenario
    if first < delay or stop <= first or not np.isfinite(values[first - delay : stop - delay]).all():
        raise ValueError(f"Missing sessions or trading signals for {period}")

    cash, shares = float(CAPITAL), 0
    daily, fills = [], []
    blocked, limited = 0, 0
    for i in range(first, stop):
        signal = i - delay
        weight = float(np.clip(values[signal], 0, 1))
        price = float(opens[i])
        opening_equity = cash + shares * price
        delta = 0
        if abs(shares * price / opening_equity - weight) >= BAND:
            wanted = int((opening_equity * weight / price) // LOT) * LOT - shares
            delta = max(-caps[i], min(caps[i], wanted))
            limited += delta != wanted
            prior_close = float(closes[i - 1])
            upper = math.floor(prior_close * (1 + PRICE_LIMIT) * 1000 + 0.5) / 1000
            lower = math.floor(prior_close * (1 - PRICE_LIMIT) * 1000 + 0.5) / 1000
            if (delta > 0 and price >= upper - 1e-9) or (delta < 0 and price <= lower + 1e-9):
                blocked += 1
                delta = 0
            if delta > 0:
                affordable = int((cash - MIN_FEE) / (price * (1 + fee_rate + slippage_rate)) // LOT) * LOT
                delta = min(delta, max(0, affordable))
                while delta > 0 and delta * price * (1 + slippage_rate) + max(MIN_FEE, delta * price * fee_rate) > cash:
                    delta -= LOT
        notional = abs(delta) * price
        commission = max(MIN_FEE, notional * fee_rate) if delta else 0.0
        slippage = notional * slippage_rate
        cash -= delta * price + commission + slippage
        shares += delta
        if cash < -1e-6 or shares < 0 or shares % LOT:
            raise RuntimeError(f"Failed cash or share constraints on {dates[i]}")
        close_equity = cash + shares * closes[i]
        exposure = shares * closes[i] / close_equity
        if not ledger:
            daily.append(exposure)
            continue
        daily.append((dates[i], dates[signal], weight, exposure, opening_equity, close_equity,
                      cash, shares, notional, commission, slippage, int(caps[i])))
        if delta:
            fills.append((dates[i], dates[signal], delta, price, notional, commission, slippage,
                          weight, int(caps[i]), cash, shares))

    if not ledger:
        return float(np.mean(daily))
    return (
        pd.DataFrame(daily, columns=[
            "date", "signal_date", "target_weight", "exposure", "opening_equity", "equity",
            "cash", "shares", "traded_notional", "commission", "slippage", "adv_capacity_shares",
        ]),
        pd.DataFrame(fills, columns=[
            "date", "signal_date", "signed_shares", "open_proxy", "notional", "commission",
            "slippage", "target_weight", "adv_capacity_shares", "cash_after", "shares_after",
        ]),
        {"blocked_orders": int(blocked), "volume_limited_orders": int(limited)},
    )


def calibrate(train_bars, base, lab):
    if train_bars.index[-1] >= pd.Timestamp(PERIODS["train"][1]):
        raise ValueError("Calibration requires bars strictly before the validation split")
    targets = build_targets(train_bars, base, lab)
    market = Market.from_bars(train_bars)
    period = PERIODS["train"]
    base_case = SCENARIOS["base"]
    reference = simulate(market, targets["C_V50_voltarget_12"], period, base_case, ledger=False)
    rows, chosen = [], {}
    for name, signal in (("B_V5_0_fixed_scale", "A_V5_0"), ("E_votes_fixed_scale", "votes")):
        candidates = []
        for points in range(101):
            k = points / 100
            exposure = simulate(market, k * targets[signal], period, base_case, ledger=False)
            candidates.append({
                "strategy": name, "k": k, "train_exposure": exposure,
                "target_train_exposure": reference, "absolute_gap": abs(exposure - reference),
            })
        chosen[name] = min(candidates, key=lambda row: (row["absolute_gap"], -row["k"]))
        rows.extend(candidates)
    return chosen, rows


def summarize(daily, fills, diagnostics):
    equity = np.r_[CAPITAL, daily.equity.to_numpy()]
    returns = equity[1:] / equity[:-1] - 1
    sigma = returns.std(ddof=1) if len(returns) > 1 else 0.0
    years = max((daily.date.iloc[-1] - daily.date.iloc[0]).days, 1) / 365.25
    return {
        "start": daily.date.iloc[0].date().isoformat(),
        "end": daily.date.iloc[-1].date().isoformat(),
        "sessions": len(daily),
        "cagr": (equity[-1] / CAPITAL) ** (1 / years) - 1,
        "net_return": equity[-1] / CAPITAL - 1,
        "max_drawdown": (equity / np.maximum.accumulate(equity) - 1).min(),
        "sharpe_rf0": float(returns.mean() / sigma * np.sqrt(ANNUAL_SESSIONS)) if sigma else None,
        "annual_turnover": (daily.traded_notional / daily.opening_equity).mean() * ANNUAL_SESSIONS,
        "commission": daily.commission.sum(),
        "slippage": daily.slippage.sum(),
        "total_cost": (daily.commission + daily.slippage).sum(),
        "average_exposure": daily.exposure.mean(),
        "trade_count": len(fills),
        **diagnostics,
    }


def comparison_table(metrics):
    comparisons = {
        "C_vs_B": ("C_V50_voltarget_12", "B_V5_0_fixed_scale"),
        "C_vs_E": ("C_V50_voltarget_12", "E_votes_fixed_scale"),
        "F_vs_C": ("F_vol12_smooth5", "C_V50_voltarget_12"),
    }
    results = []
    fields = ("cagr", "max_drawdown", "sharpe_rf0", "annual_turnover", "total_cost", "average_exposure")
    for (period, scenario), group in metrics.groupby(["period", "scenario"], sort=False):
        indexed = group.set_index("strategy")
        for name, (lhs, rhs) in comparisons.items():
            deltas = {key: indexed.at[lhs, key] - indexed.at[rhs, key] for key in fields}
            results.append({
                "period": period, "scenario": scenario, "comparison": name,
                "within_exposure_tolerance": abs(deltas["average_exposure"]) <= EXPOSURE_TOLERANCE,
                **{f"delta_{key}": value for key, value in deltas.items()},
            })
    return pd.DataFrame(results)


def hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(research, csv, out):
    # Import the audited V5.2 signal code without creating bytecode in its directory.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    bars = base.load_bars(csv)
    train_bars = bars.loc[bars.index < PERIODS["train"][1]]
    chosen, candidates = calibrate(train_bars, base, lab)
    out.mkdir(parents=True, exist_ok=False)
    pd.DataFrame(candidates).to_csv(out / "training_calibration_grid.csv", index=False)
    save_json(out / "calibration.json", {
        "last_input_date": train_bars.index[-1].date().isoformat(),
        "rule": "Grid 0.00 to 1.00, step 0.01. Minimize absolute train exposure gap to C; ties take larger k.",
        "basis": "Mean daily realized close exposure with identical base execution.",
        "frozen": chosen,
    })

    snapshot = bars.loc[bars.index < PERIODS["historical_exploratory"][1]]
    targets = build_targets(snapshot, base, lab)
    targets["B_V5_0_fixed_scale"] = chosen["B_V5_0_fixed_scale"]["k"] * targets["A_V5_0"]
    targets["E_votes_fixed_scale"] = chosen["E_votes_fixed_scale"]["k"] * targets["votes"]
    market = Market.from_bars(snapshot)
    rows, ledgers, trades = [], [], []
    for period, bounds in PERIODS.items():
        for scenario, settings in SCENARIOS.items():
            if period != "validation" and scenario != "base":
                continue
            for strategy in STRATEGIES:
                daily, fills, diagnostics = simulate(market, targets[strategy], bounds, settings)
                dimensions = {"period": period, "scenario": scenario, "strategy": strategy}
                rows.append({**dimensions, **summarize(daily, fills, diagnostics)})
                ledgers.append(daily.assign(**dimensions))
                if not fills.empty:
                    trades.append(fills.assign(**dimensions))

    metrics = pd.DataFrame(rows)
    metrics.to_csv(out / "metrics.csv", index=False, encoding="utf-8-sig")
    pd.concat(ledgers, ignore_index=True).to_csv(out / "daily_ledger.csv", index=False)
    pd.concat(trades, ignore_index=True).to_csv(out / "trades.csv", index=False)
    comparison_table(metrics).to_csv(out / "comparisons.csv", index=False)
    files = [csv, Path(__file__), Path(base.__file__), Path(lab.__file__)]
    save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": hash_file(p)} for p in files],
        "input_rows": len(bars), "evaluated_input_rows": len(snapshot),
        "first_input_date": snapshot.index[0].date().isoformat(),
        "last_input_date": snapshot.index[-1].date().isoformat(),
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "periods_start_inclusive_end_exclusive": PERIODS,
        "scenarios_fee_slippage_delay": SCENARIOS,
        "strategies": STRATEGIES,
        "capital": CAPITAL, "minimum_fee": MIN_FEE, "lot_size": LOT, "rebalance_band": BAND,
        "adv_sessions": ADV_SESSIONS, "max_participation": PARTICIPATION, "price_limit_proxy": PRICE_LIMIT,
        "exposure_comparison_tolerance": EXPOSURE_TOLERANCE,
        "execution": "Independent cash start per split. Signal at close, size and fill at execution open proxy. Capacity uses only preceding sessions. Opening tradability uses open and prior close only. No forced exit.",
        "limitations": "Unadjusted prices, volume in board lots. Open fills are simulated. No order-book data, full suspension model, cash yield, or distributions. 2024+ is descriptive only.",
        "turnover": "252 * mean(daily absolute traded notional / opening equity before fill)",
    })
    columns = ["strategy", "cagr", "max_drawdown", "sharpe_rf0", "annual_turnover", "total_cost", "average_exposure"]
    print(metrics.loc[(metrics.period == "validation") & (metrics.scenario == "base"), columns].to_string(index=False))
    print(f"Results: {out.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True, help="Read-only V5.2 research directory")
    parser.add_argument("--csv", type=Path, required=True, help="Daily CSV snapshot")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    run(args.research, args.csv, args.out)
