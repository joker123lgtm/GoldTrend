"""Evaluate a weekly recovery rule using orders sized before the opening price is known."""

import argparse
from dataclasses import dataclass
import math
from pathlib import Path
import platform
import sys

import numpy as np
import pandas as pd

import equal_exposure as exp
import weekly_vol_walkforward as weekly

ASYMMETRIC = "H_vol12_fast_cut"
MATCHED = "I_weekly_fixed_scale"
STRATEGIES = ("A_V5_0", weekly.DAILY, weekly.WEEKLY, ASYMMETRIC, MATCHED)
COMPARISONS = (("H_vs_G", ASYMMETRIC, weekly.WEEKLY), ("H_vs_I", ASYMMETRIC, MATCHED),
               ("H_vs_C", ASYMMETRIC, weekly.DAILY), ("H_vs_A", ASYMMETRIC, "A_V5_0"))
FIELDS = ("cagr", "sharpe_rf0", "max_drawdown", "average_exposure", "annual_turnover",
          "total_cost", "trade_count", "cash_gap_rejections")


def risk_reference(daily_vol, weekly_vol):
    """Increase the risk estimate at each close, with recovery only in a new week."""
    weeks = daily_vol.index.to_period("W-SUN")
    peak_this_week = daily_vol.groupby(weeks).cummax()
    return weekly_vol.where(weekly_vol.ge(peak_this_week), peak_this_week).where(weekly_vol.notna())


def build_targets(bars, base, lab):
    targets = weekly.build_signals(bars, base, lab)
    vol = base.build_signals(bars)["vol60"]
    guard = risk_reference(vol, targets["weekly_volatility"])
    targets[ASYMMETRIC] = (targets["votes"] * (0.12 / guard)).clip(upper=1)
    targets["vol60"] = vol
    targets["risk_reference"] = guard
    return targets


@dataclass(frozen=True)
class Order:
    signed_shares: int
    sizing_reference: float
    capacity_shares: int
    capacity_limited: bool


def charges(quantity, price, fee_rate, slip_rate):
    gross = abs(quantity) * price
    return (max(exp.MIN_FEE, gross * fee_rate), gross * slip_rate) if quantity else (0.0, 0.0)


def buy_cash_needed(quantity, price, fee_rate, slip_rate):
    fee, slip = charges(quantity, price, fee_rate, slip_rate)
    return quantity * price + fee + slip


def plan_order(cash, shares, target, prior_close, capacity, fee_rate, slip_rate):
    """Form a specific order before the opening price or full session volume is known."""
    equity = cash + shares * prior_close
    desired = 0
    if abs(shares * prior_close / equity - target) >= exp.BAND:
        desired = math.floor((equity * target / prior_close) / exp.LOT) * exp.LOT - shares
    qty = max(-capacity, min(capacity, desired))
    limited = qty != desired
    if qty > 0:
        lot_notional = exp.LOT * prior_close
        fee_floor_budget = (cash - exp.MIN_FEE) / (lot_notional * (1 + slip_rate))
        proportional_budget = cash / (lot_notional * (1 + fee_rate + slip_rate))
        affordable = max(0, math.floor(min(fee_floor_budget, proportional_budget)) * exp.LOT)
        qty = min(qty, affordable)
        while qty > 0 and buy_cash_needed(qty, prior_close, fee_rate, slip_rate) > cash:
            qty -= exp.LOT
    return Order(int(qty), prior_close, int(capacity), bool(limited))


def opening_outcome(order, cash, opening_price, fee_rate, slip_rate):
    qty = order.signed_shares
    prior_close = order.sizing_reference
    if not qty:
        return "no_order"
    upper = math.floor(prior_close * (1 + exp.PRICE_LIMIT) * 1000 + 0.5) / 1000
    lower = math.floor(prior_close * (1 - exp.PRICE_LIMIT) * 1000 + 0.5) / 1000
    if (qty > 0 and opening_price >= upper - 1e-9) or (qty < 0 and opening_price <= lower + 1e-9):
        return "price_limit_no_fill"
    if qty > 0 and buy_cash_needed(qty, opening_price, fee_rate, slip_rate) > cash + 1e-8:
        return "cash_gap_no_fill"
    return "proxy_fill"


def simulate(market, signal, bounds, scenario, *, ledger=True):
    dates = market.dates
    first, stop = dates.searchsorted(pd.to_datetime(list(bounds)))
    fee_rate, slip_rate, delay = scenario
    targets = signal.to_numpy()
    if first < delay or stop <= first or not np.isfinite(targets[first - delay:stop - delay]).all():
        raise ValueError(f"Insufficient history or evaluation data for {bounds}")
    cash, shares = float(exp.CAPITAL), 0
    daily, orders = [], []
    for i in range(first, stop):
        signal_i = i - delay
        target = float(targets[signal_i])
        order = plan_order(cash, shares, target, float(market.closes[i - 1]), market.caps[i], fee_rate, slip_rate)
        px = float(market.opens[i])
        opening_equity = cash + shares * px
        status = opening_outcome(order, cash, px, fee_rate, slip_rate)
        qty = order.signed_shares if status == "proxy_fill" else 0
        fee, slip = charges(qty, px, fee_rate, slip_rate)
        cash -= qty * px + fee + slip
        shares += qty
        if cash < -1e-6 or shares < 0 or shares % exp.LOT:
            raise RuntimeError(f"Account constraint failed at {dates[i]}")
        marked = shares * market.closes[i]
        equity = cash + marked
        exposure = marked / equity
        if not ledger:
            daily.append(exposure)
            continue
        daily.append((dates[i], dates[signal_i], target, exposure, opening_equity, equity, cash,
                      shares, abs(qty) * px, fee, slip, order.capacity_limited))
        if order.signed_shares:
            orders.append((dates[i], dates[signal_i], dates[i - 1], target, order.sizing_reference,
                           px, order.capacity_shares, order.signed_shares, qty, status, fee, slip))

    if not ledger:
        return float(np.mean(daily))
    return pd.DataFrame(daily, columns=[
        "date", "signal_date", "target_weight", "exposure", "opening_equity", "equity", "cash",
        "shares", "traded_notional", "commission", "slippage", "capacity_limited",
    ]), pd.DataFrame(orders, columns=[
        "date", "signal_date", "order_input_date", "target_weight", "sizing_reference",
        "open_proxy", "adv_capacity_shares", "signed_planned_shares", "signed_filled_shares",
        "status", "commission", "slippage",
    ])


def fit_control(train, market, end):
    if len(market.dates) == 0 or market.dates[-1] >= pd.Timestamp(end):
        raise ValueError(f"Calibration received data on or after {end}")
    bounds = weekly.TRAIN_START, end
    scenario = exp.SCENARIOS["base"]
    wanted = simulate(market, train[ASYMMETRIC], bounds, scenario, ledger=False)
    rows = []
    for points in range(101):
        k = points / 100
        actual = simulate(market, k * train[weekly.WEEKLY], bounds, scenario, ledger=False)
        rows.append({"k": k, "train_exposure": actual, "reference": wanted, "gap": abs(wanted - actual)})
    return min(rows, key=lambda row: (row["gap"], -row["k"])), rows


def compare(metrics):
    rows = []
    for (fold, scenario), group in metrics.groupby(["fold", "scenario"], sort=False):
        indexed = group.set_index("strategy")
        for name, lhs, rhs in COMPARISONS:
            deltas = {field: indexed.at[lhs, field] - indexed.at[rhs, field] for field in FIELDS}
            rows.append({"fold": fold, "scenario": scenario, "comparison": name,
                         "matched": abs(deltas["average_exposure"]) <= exp.EXPOSURE_TOLERANCE,
                         **{f"delta_{field}": delta for field, delta in deltas.items()}})
    return pd.DataFrame(rows)


def verify_information_cutoff(bars, base, lab, signals):
    dates = pd.to_datetime(["2023-12-29", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-08"])
    current = pd.Series([0.2, 0.2, 0.3, 0.1, 0.08], index=dates)
    anchor = pd.Series([0.15, 0.2, 0.2, 0.2, 0.1], index=dates)
    np.testing.assert_allclose(risk_reference(current, anchor), [0.2, 0.2, 0.3, 0.3, 0.1])
    for start, _ in weekly.FOLDS.values():
        prefix = bars.loc[bars.index < start]
        pd.testing.assert_frame_equal(build_targets(prefix, base, lab), signals.loc[prefix.index], check_exact=True)
    fee, slip, _ = exp.SCENARIOS["base"]
    order = plan_order(100_000, 0, 1, 5.0, 50_000, fee, slip)
    assert order.signed_shares == 19_900
    assert opening_outcome(order, 100_000, 5.0, fee, slip) == "proxy_fill"
    assert opening_outcome(order, 100_000, 5.05, fee, slip) == "cash_gap_no_fill"

    # Changing execution-day data may alter fill status, but cannot alter the submitted quantity.
    bounds = weekly.FOLDS["2022-2023"]
    select = signals[weekly.DAILY]
    _, original = simulate(exp.Market.from_bars(bars), select, bounds, exp.SCENARIOS["base"])
    day = original.iloc[0].date
    changed = bars.copy()
    changed.loc[day, ["open", "close"]] *= 1.01
    changed.loc[day, "volume"] *= 2
    _, changed_orders = simulate(
        exp.Market.from_bars(changed), build_targets(changed, base, lab)[weekly.DAILY],
        bounds, exp.SCENARIOS["base"],
    )
    fields = ["order_input_date", "signal_date", "target_weight", "sizing_reference",
              "adv_capacity_shares", "signed_planned_shares"]
    pd.testing.assert_frame_equal(
        original.loc[original.date.eq(day), fields].reset_index(drop=True),
        changed_orders.loc[changed_orders.date.eq(day), fields].reset_index(drop=True),
    )


def run(research, csv, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    data = base.load_bars(csv)
    bars = data.loc[data.index < weekly.FOLDS["2022-2023"][1]]
    grid, frozen = [], {}
    for fold, (start, _) in weekly.FOLDS.items():
        train = bars.loc[bars.index < start]
        selected, candidates = fit_control(build_targets(train, base, lab), exp.Market.from_bars(train), start)
        frozen[fold] = {**selected, "last_training_date": train.index[-1].date().isoformat()}
        grid.extend({"fold": fold, **row} for row in candidates)

    signals = build_targets(bars, base, lab)
    verify_information_cutoff(bars, base, lab, signals)
    out.mkdir(parents=True, exist_ok=False)
    exp.save_json(out / "frozen_calibration.json", frozen)
    pd.DataFrame(grid).to_csv(out / "training_grid.csv", index=False)
    signals.to_csv(out / "close_signals.csv", index_label="signal_date")
    market = exp.Market.from_bars(bars)
    metrics, ledgers, all_orders = [], [], []
    for fold, bounds in weekly.FOLDS.items():
        control = frozen[fold]["k"] * signals[weekly.WEEKLY]
        for scenario, settings in exp.SCENARIOS.items():
            for strategy in STRATEGIES:
                target = control if strategy == MATCHED else signals[strategy]
                daily, orders = simulate(market, target, bounds, settings)
                labels = {"fold": fold, "scenario": scenario, "strategy": strategy}
                fills = orders.loc[orders.status.eq("proxy_fill")]
                stats = exp.summarize(daily, fills, {
                    "planned_orders": len(orders),
                    "cash_gap_rejections": int(orders.status.eq("cash_gap_no_fill").sum()),
                    "price_limit_no_fills": int(orders.status.eq("price_limit_no_fill").sum()),
                    "volume_limited_orders": int(daily.capacity_limited.sum()),
                })
                metrics.append({**labels, **stats})
                ledgers.append(daily.assign(**labels))
                all_orders.append(orders.assign(**labels))
    metrics = pd.DataFrame(metrics)
    metrics.to_csv(out / "metrics.csv", index=False)
    compare(metrics).to_csv(out / "comparisons.csv", index=False)
    pd.concat(ledgers, ignore_index=True).to_csv(out / "daily_ledger.csv", index=False)
    pd.concat(all_orders, ignore_index=True).to_csv(out / "orders.csv", index=False)
    files = [csv, Path(__file__), Path(exp.__file__), Path(weekly.__file__), Path(base.__file__), Path(lab.__file__)]
    exp.save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "input_rows": len(data), "input_last_date": data.index[-1].date().isoformat(),
        "evaluated_inputs_through": bars.index[-1].date().isoformat(),
        "folds_start_inclusive_end_exclusive": weekly.FOLDS,
        "training_start": weekly.TRAIN_START,
        "scenarios_fee_slippage_delay": exp.SCENARIOS,
        "preopen_rules": {
            "capital": exp.CAPITAL, "minimum_fee": exp.MIN_FEE, "lot_size": exp.LOT,
            "rebalance_band": exp.BAND, "adv_sessions": exp.ADV_SESSIONS,
            "max_participation": exp.PARTICIPATION, "price_limit_proxy": exp.PRICE_LIMIT,
            "quantity": "Target and previous close, starting cash/shares and prior ADV. No future quantity resizing.",
            "fill": "Actual daily open is a proxy. Fill whole planned order if price and cash pass; otherwise no fill.",
        },
        "candidate": "max(last observed prior week's vol60, current week's running maximum of daily vol60)"
                     " as denominator for min(1, votes * 0.12 / vol). No tuned signal parameters.",
        "control": "Scale weekly G with k=0..1 step 0.01, minimizing train exposure difference to H,"
                   " larger k breaks ties. Freeze by fold before evaluation.",
        "acceptance": "Look for higher net CAGR and Sharpe with shallower maximum drawdown versus controls,"
                      " across chronological folds and stresses; exposure attribution requires gap <= 1 pp.",
        "exposure_tolerance": exp.EXPOSURE_TOLERANCE,
        "limitations": "Historical daily OHLCV only. No auction volume/priority, intraday order book,"
                       " broker order acceptance, partial fills, cash yield or distributions. No 2024+ selection.",
    })
    print(metrics.loc[metrics.scenario.eq("base"), ["fold", "strategy", *FIELDS]].round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.research, args.csv, args.out)
