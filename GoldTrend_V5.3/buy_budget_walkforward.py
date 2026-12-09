"""Compare two pre-open cash-reservation policies with the audited order model."""

import argparse
from dataclasses import replace
import math
from pathlib import Path
import platform
import sys

import numpy as np
import pandas as pd

import equal_exposure as exp
import preopen_risk_walkforward as preopen
import weekly_vol_walkforward as weekly

TICKS_PER_YUAN = 1000
GAP_QUANTILE = 0.95
MODES = ("prior_close", "q95_reserve", "upper_limit_reserve")
STRATEGIES = ("A_V5_0", weekly.DAILY, weekly.WEEKLY, preopen.ASYMMETRIC)


def fit_gap_buffer(train, cutoff):
    if train.empty or train.index[-1] >= pd.Timestamp(cutoff):
        raise ValueError("Gap buffer must be estimated strictly before evaluation")
    gaps = train.open.div(train.close.shift(1)).sub(1).loc[weekly.TRAIN_START:].dropna()
    return {
        "observations": len(gaps),
        "q95_up_gap": max(0.0, float(gaps.quantile(GAP_QUANTILE))),
        "last_input_date": train.index[-1].date().isoformat(),
    }


def reserve_buy(order, cash, fee, slip, uplift):
    """Cap a planned buy using pre-open information, and set an affordable price ceiling."""
    previous = order.sizing_reference
    upper_ticks = math.floor(previous * (1 + exp.PRICE_LIMIT) * TICKS_PER_YUAN + 0.5)
    budget_ticks = min(upper_ticks, math.ceil(previous * (1 + uplift) * TICKS_PER_YUAN - 1e-9))
    budget_price = budget_ticks / TICKS_PER_YUAN
    quantity = order.signed_shares
    while quantity > 0 and preopen.buy_cash_needed(quantity, budget_price, fee, slip) > cash:
        quantity -= exp.LOT
    if quantity == 0:
        return replace(order, signed_shares=0), budget_price, None, 0.0

    # Both sides of max(minimum fee, proportional fee) must fit in the balance.
    floor_price = (cash - exp.MIN_FEE) / (quantity * (1 + slip))
    proportion_price = cash / (quantity * (1 + fee + slip))
    affordable_ticks = math.floor(min(floor_price, proportion_price) * TICKS_PER_YUAN)
    limit_ticks = min(upper_ticks, affordable_ticks)
    reserve = preopen.buy_cash_needed(quantity, limit_ticks / TICKS_PER_YUAN, fee, slip)
    if limit_ticks < budget_ticks or reserve > cash + 1e-8:
        raise RuntimeError("Limit price cannot be supported by the reserved cash")
    return replace(order, signed_shares=quantity), budget_price, limit_ticks / TICKS_PER_YUAN, reserve


def simulate(market, signal, bounds, settings, uplift):
    dates = market.dates
    first, stop = dates.searchsorted(pd.to_datetime(list(bounds)))
    fee_rate, slip_rate, delay = settings
    weights = signal.to_numpy()
    if first < delay or stop <= first or not np.isfinite(weights[first - delay:stop - delay]).all():
        raise ValueError(f"Insufficient history or evaluation data for {bounds}")
    cash, shares = float(exp.CAPITAL), 0
    daily, orders = [], []
    for i in range(first, stop):
        signal_i = i - delay
        target = float(weights[signal_i])
        order = preopen.plan_order(cash, shares, target, float(market.closes[i - 1]),
                                   market.caps[i], fee_rate, slip_rate)
        initial_quantity = order.signed_shares
        budget_price, buy_limit, cash_reserved = None, None, 0.0
        if initial_quantity > 0 and uplift is not None:
            order, budget_price, buy_limit, cash_reserved = reserve_buy(order, cash, fee_rate, slip_rate, uplift)

        px = float(market.opens[i])
        opening_equity = cash + shares * px
        status = preopen.opening_outcome(order, cash, px, fee_rate, slip_rate)
        if initial_quantity:
            if order.signed_shares == 0:
                status = "reserve_no_order"
            elif buy_limit is not None and px > buy_limit + 1e-9 and status != "price_limit_no_fill":
                status = "cash_limit_no_fill"
            elif buy_limit is not None and status == "cash_gap_no_fill":
                raise RuntimeError("Cash rejection despite a feasible buy limit")
        filled = order.signed_shares if status == "proxy_fill" else 0
        fee, slip = preopen.charges(filled, px, fee_rate, slip_rate)
        if initial_quantity:
            orders.append((dates[i], dates[signal_i], dates[i - 1], target, order.sizing_reference,
                           budget_price, buy_limit, px, order.capacity_shares, cash, cash_reserved,
                           initial_quantity, order.signed_shares, filled, status, fee, slip))
        cash -= filled * px + fee + slip
        shares += filled
        if cash < -1e-6 or shares < 0 or shares % exp.LOT:
            raise RuntimeError(f"Account constraint failed at {dates[i]}")
        marked = shares * market.closes[i]
        equity = cash + marked
        daily.append((dates[i], dates[signal_i], opening_equity, equity, marked / equity, cash,
                      shares, abs(filled) * px, fee, slip))

    return pd.DataFrame(daily, columns=[
        "date", "signal_date", "opening_equity", "equity", "exposure", "cash", "shares",
        "traded_notional", "commission", "slippage",
    ]), pd.DataFrame(orders, columns=[
        "date", "signal_date", "order_input_date", "target_weight", "sizing_reference", "budget_price",
        "buy_limit", "open_proxy", "adv_capacity_shares", "cash_before", "cash_reserved",
        "unbuffered_shares", "planned_shares", "filled_shares", "status", "commission", "slippage",
    ])


def results_for(daily, orders):
    status = orders.status.value_counts()
    filled = orders.loc[orders.status.eq("proxy_fill")]
    return exp.summarize(daily, filled, {
        "planned_opportunities": len(orders),
        "missed_opportunities": len(orders) - len(filled),
        "cash_gap_no_fill": int(status.get("cash_gap_no_fill", 0)),
        "cash_limit_no_fill": int(status.get("cash_limit_no_fill", 0)),
        "reserve_no_order": int(status.get("reserve_no_order", 0)),
        "price_limit_no_fill": int(status.get("price_limit_no_fill", 0)),
        "reduced_order_sizes": int(orders.planned_shares.ne(orders.unbuffered_shares).sum()),
    })


def contrast(metrics):
    fields = ("cagr", "sharpe_rf0", "max_drawdown", "average_exposure", "total_cost",
              "trade_count", "missed_opportunities", "cash_gap_no_fill", "cash_limit_no_fill")
    rows = []
    for (fold, strategy, scenario), result in metrics.groupby(["fold", "strategy", "scenario"], sort=False):
        named = result.set_index("mode")
        for mode in MODES[1:]:
            differences = {key: named.at[mode, key] - named.at[MODES[0], key] for key in fields}
            rows.append({"fold": fold, "strategy": strategy, "scenario": scenario, "mode": mode,
                         **{f"delta_{key}": value for key, value in differences.items()}})
    return pd.DataFrame(rows)


def verify_fixture():
    fee, slip, _ = exp.SCENARIOS["base"]
    cash = 100_000
    order = preopen.plan_order(cash, 0, 1, 5.0, 100_000, fee, slip)
    assert preopen.opening_outcome(order, cash, 5.05, fee, slip) == "cash_gap_no_fill"
    softened, reserve_reference, limit, reserved = reserve_buy(order, cash, fee, slip, 0.01)
    assert reserve_reference == 5.05 and limit >= reserve_reference and reserved <= cash
    assert 0 < softened.signed_shares < order.signed_shares
    assert preopen.opening_outcome(softened, cash, 5.05, fee, slip) == "proxy_fill"
    protected, reserve_reference, limit, reserved = reserve_buy(order, cash, fee, slip, exp.PRICE_LIMIT)
    assert reserve_reference == limit == 5.5 and reserved <= cash
    assert preopen.opening_outcome(protected, cash, 5.499, fee, slip) == "proxy_fill"
    assert preopen.opening_outcome(protected, cash, 5.5, fee, slip) == "price_limit_no_fill"


def run(research, csv, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    data = base.load_bars(csv)
    bars = data.loc[data.index < weekly.FOLDS["2022-2023"][1]]
    buffers = {fold: fit_gap_buffer(bars.loc[bars.index < start], start)
               for fold, (start, _) in weekly.FOLDS.items()}
    verify_fixture()
    out.mkdir(parents=True, exist_ok=False)
    exp.save_json(out / "frozen_gap_buffer.json", buffers)

    targets = preopen.build_targets(bars, base, lab)
    market = exp.Market.from_bars(bars)
    rows, ledgers, log = [], [], []
    for fold, bounds in weekly.FOLDS.items():
        uplifts = (None, buffers[fold]["q95_up_gap"], exp.PRICE_LIMIT)
        for scenario, settings in exp.SCENARIOS.items():
            for strategy in STRATEGIES:
                for mode, uplift in zip(MODES, uplifts):
                    daily, orders = simulate(market, targets[strategy], bounds, settings, uplift)
                    key = {"fold": fold, "scenario": scenario, "strategy": strategy, "mode": mode}
                    rows.append({**key, **results_for(daily, orders)})
                    ledgers.append(daily.assign(**key))
                    log.append(orders.assign(**key))
    metrics = pd.DataFrame(rows)
    metrics.to_csv(out / "metrics.csv", index=False)
    contrast(metrics).to_csv(out / "comparisons.csv", index=False)
    pd.concat(ledgers, ignore_index=True).to_csv(out / "daily_ledger.csv", index=False)
    pd.concat(log, ignore_index=True).to_csv(out / "orders.csv", index=False)
    files = [csv, Path(__file__), Path(exp.__file__), Path(weekly.__file__),
             Path(preopen.__file__), Path(base.__file__), Path(lab.__file__)]
    exp.save_json(out / "run_manifest.json", {
        "inputs_and_code": [{"path": str(p.resolve()), "sha256": exp.hash_file(p)} for p in files],
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "input_rows": len(data), "last_evaluation_bar": bars.index[-1].date().isoformat(),
        "folds_start_inclusive_end_exclusive": weekly.FOLDS,
        "training_start": weekly.TRAIN_START, "gap_quantile": GAP_QUANTILE,
        "scenarios_fee_slippage_delay": exp.SCENARIOS, "strategies": STRATEGIES,
        "controls": {"cash": exp.CAPITAL, "min_fee": exp.MIN_FEE, "lot": exp.LOT,
                     "band": exp.BAND, "adv_days": exp.ADV_SESSIONS, "adv_fraction": exp.PARTICIPATION,
                     "price_limit_proxy": exp.PRICE_LIMIT, "tick": 1 / TICKS_PER_YUAN},
        "modes": {
            MODES[0]: "Size and budget at the previous close with no affordability price ceiling.",
            MODES[1]: "Use training-only upward overnight gap quantile and an affordable buy limit.",
            MODES[2]: "Reserve cash for a buy at the existing simulated upper daily price limit.",
        },
        "decision_rule": "Check overall missed opportunities (including limit misses), position impact,"
                         " net CAGR, Sharpe and drawdown under the same causal execution basis.",
        "limitations": "Cash limits are modeled, not sent to a broker. Open is only a fill proxy;"
                       " actual auction queue, partial fills, broker reservations and fees are unobserved.",
    })
    last = metrics.loc[(metrics.fold == "2022-2023") & (metrics.scenario == "base")]
    print(last[["strategy", "mode", "cagr", "sharpe_rf0", "max_drawdown", "missed_opportunities"]]
          .round(6).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.research, args.csv, args.out)
