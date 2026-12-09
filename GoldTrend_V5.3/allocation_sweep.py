"""Compare funded allocations, train-only weight policies and annual rebalancing."""

import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import etf_strategy_walkforward as etf
import preopen_risk_walkforward as orders
import robustness_audit as robust


CAPITAL = exp.CAPITAL
GOLD, CSI, NASDAQ = "518880", "510300", "513100"
ADDITIVE = ["opening_equity", "equity", "position_value", "traded_notional", "commission", "slippage", "trade_count"]
REFERENCE = "G80_NAS20_ONCE"


def load(archive, research, cutoff):
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base

    quotes = {symbol: archive / "data" / f"{symbol}_daily_unadjusted.csv" for symbol in (GOLD, CSI, NASDAQ)}
    actions_path = archive / "quality/confirmed_corporate_actions.csv"
    dividend_path = archive / "quality/510300_cash_distributions_vendor_checked.csv"
    frozen_path = research / "518880_daily.csv"
    actions = pd.read_csv(actions_path, dtype={"symbol": str},
                          parse_dates=["record_or_conversion_date", "first_affected_trade_date"])
    dividends = pd.read_csv(dividend_path, dtype={"symbol": str}, parse_dates=["record_date", "ex_date", "payable_date"])
    gold = base.load_bars(frozen_path)
    gold = gold.loc[gold.index < cutoff]
    shared = etf.gold_weights(gold, base)
    markets, targets = {}, {}
    for symbol, path in quotes.items():
        bars = base.load_bars(path)
        bars = bars.loc[bars.index < cutoff]
        market = etf.Market.load(bars, gold.index, actions.loc[actions.symbol.eq(symbol)],
                                 dividends.loc[dividends.symbol.eq(symbol)])
        markets[symbol] = market
        targets[symbol] = etf.targets_for(symbol, market.bars.signal_close, shared, base)
    return markets, targets, [*quotes.values(), actions_path, dividend_path, frozen_path, Path(base.__file__)]


def allocations(plan):
    grid = {}
    for equity in plan["nasdaq_weight_grid"]:
        gold = (GOLD, "G", 100 - equity, False)
        rules = plan["nasdaq_rules"] if equity else ["HOLD"]
        for rule in rules:
            label = "VOL" if rule != "HOLD" else "HOLD"
            grid[f"G{100-equity}_NAS{equity}_{label}" if equity else "G100"] = tuple(
                leg for leg in (gold, (NASDAQ, rule, equity, False)) if leg[2])
    checks = {REFERENCE: ((GOLD, "G", 80, False), (NASDAQ, "HOLD", 20, True)),
              "G40_CSI20_NAS40": ((GOLD, "G", 40, False), (CSI, "SMA200", 20, False), (NASDAQ, "HOLD", 40, False)),
              "CORE50_G40_NAS60": ((GOLD, "CORE50_G", 40, False), (NASDAQ, "HOLD", 60, False))}
    return grid, {name: checks[name] for name in [REFERENCE, *plan["diversification_controls"]]}


def sleeve_runs(cases, markets, targets, bounds, scenario, buffers):
    cache = {}
    for name, legs in cases.items():
        total = None
        for leg in legs:
            if leg not in cache:
                symbol, rule, percent, once = leg
                daily = etf.simulate(markets[symbol], targets[symbol][rule], bounds, scenario,
                                     buffers[symbol], CAPITAL * percent / 100, passive=once)
                daily["trade_count"] = daily.filled.ne(0).astype(int)
                cache[leg] = daily.set_index("date")[ADDITIVE]
            part = cache[leg]
            if total is not None and not total.index.equals(part.index):
                raise ValueError("Sleeve calendars differ")
            total = part.copy() if total is None else total.add(part)
        yield name, etf.with_daily_metrics(total.reset_index(), CAPITAL)


def passive_rebalance(markets, bounds, scenario, buffers, nas_weight, annual):
    # Both funds have no in-scope cash distributions. Fail instead of silently omitting one.
    pair = [markets[GOLD], markets[NASDAQ]]
    if any(market.dividends for market in pair):
        raise ValueError("This passive pair requires dividend accounting")
    dates = pair[0].calendar[(pair[0].calendar >= bounds[0]) & (pair[0].calendar < bounds[1])]
    bars = [list(market.bars.reindex(dates).itertuples()) for market in pair]
    weights = (1 - nas_weight / 100, nas_weight / 100)
    cash, shares, last_prices = float(CAPITAL), [0, 0], [0., 0.]
    fee, slip, lag = scenario
    within_year = pd.Series(dates, index=dates).groupby(dates.year).cumcount()
    rows = []
    for i, date in enumerate(dates):
        quotes = [leg[i] for leg in bars]
        prior, open_prices = [], []
        for j, (market, bar) in enumerate(zip(pair, quotes)):
            if date in market.splits:
                ratio, _ = market.splits[date]
                shares[j] = etf.converted(shares[j], ratio)
                last_prices[j] /= ratio
            prior.append(last_prices[j] if np.isnan(bar.open) else bar.reference)
            open_prices.append(last_prices[j] if np.isnan(bar.open) else bar.open)
        equity = cash + sum(qty * px for qty, px in zip(shares, prior))
        open_equity = cash + sum(qty * px for qty, px in zip(shares, open_prices))
        planned = []
        cash_budget = cash
        can_adjust = lag - 1 <= within_year.iloc[i] < lag + 4 and (annual or date.year == dates[0].year)
        for j, (market, bar, weight, symbol) in enumerate(zip(pair, quotes, weights, (GOLD, NASDAQ))):
            order = orders.Order(0, prior[j], 0, False)
            if can_adjust and np.isfinite(bar.open) and date not in market.ratios:
                desired = math.floor(equity * weight / prior[j] / exp.LOT) * exp.LOT - shares[j]
                cap = int(bar.capacity)
                quantity = max(-cap, min(cap, desired)) if abs(shares[j] * prior[j] / equity - weight) >= exp.BAND else 0
                order = orders.Order(quantity, prior[j], cap, quantity != desired)
            limit = None
            if order.signed_shares > 0:
                order, _, limit, reserved = budget.reserve_buy(order, cash_budget, fee, slip, buffers[symbol])
                cash_budget -= reserved
            planned.append((order, limit))
        traded, commission, slippage, filled_count = 0., 0., 0., 0
        for j, (bar, (order, limit)) in enumerate(zip(quotes, planned)):
            px = open_prices[j]
            filled = (order.signed_shares if (limit is None or px <= limit + 1e-9) and
                      orders.opening_outcome(order, cash, px, fee, slip) == "proxy_fill" else 0)
            commission_part, slippage_part = orders.charges(filled, px, fee, slip)
            traded += abs(filled) * px
            commission += commission_part
            slippage += slippage_part
            cash -= filled * px + commission_part + slippage_part
            shares[j] += filled
            filled_count += int(filled != 0)
            if np.isfinite(bar.close):
                last_prices[j] = bar.close
        marked = sum(qty * px for qty, px in zip(shares, last_prices))
        if min(shares) < 0 or cash < -1e-6 or cash_budget < -1e-6:
            raise ValueError("Rebalance exceeds funded holdings or cash")
        rows.append((date, open_equity, cash + marked, marked, traded, commission, slippage, filled_count,
                     cash, shares[0], shares[1]))
    daily = pd.DataFrame(rows, columns=["date", *ADDITIVE, "cash", "gold_shares", "nasdaq_shares"])
    return etf.with_daily_metrics(daily, CAPITAL)


def pick(train, limit):
    accepted = train if limit is None else train.loc[train.worst_fold_drawdown.ge(-limit / 100)]
    best = accepted.sort_values(["cagr", "worst_fold_drawdown"], ascending=False) if not accepted.empty else (
        train.sort_values(["worst_fold_drawdown", "cagr"], ascending=False))
    return best.iloc[0].strategy, not accepted.empty


def run(archive, research, registration, prior_run, out):
    plan = json.loads(registration.read_text(encoding="utf-8"))
    folds, start = plan["folds"], plan["training_start"]
    markets, targets, inputs = load(archive, research, max(end for _, end in folds.values()))
    grid, controls = allocations(plan)
    samples, training, frozen = [], [], []
    for fold, bounds in folds.items():
        buffers = {symbol: market.uplift(start, bounds[0]) for symbol, market in markets.items()}
        train = pd.DataFrame([{"strategy": name, **etf.describe(daily)} for name, daily in sleeve_runs(
            grid, markets, targets, (start, bounds[0]), exp.SCENARIOS["base"], buffers)])
        training.append(train.assign(fold=fold))
        chosen = {}
        for limit in (*plan["training_drawdown_limits_pct"], None):
            label = f"TRAIN_DD{limit}" if limit else "TRAIN_CAGR"
            name, eligible = pick(train, limit)
            chosen[label] = name
            frozen.append({"fold": fold, "policy": label, "rule": name, "train_eligible": eligible,
                           "train_end_exclusive": bounds[0], "train_drawdown_limit_pct": limit})
        for scenario, execution in exp.SCENARIOS.items():
            fixed = dict(sleeve_runs({**grid, **controls}, markets, targets, bounds, execution, buffers))
            for nas_weight in plan["annual_rebalance_controls_nasdaq_weights"]:
                for annual, label in ((False, "INITIAL"), (True, "ANNUAL")):
                    name = f"PASSIVE_G{100 - nas_weight}_NAS{nas_weight}_{label}"
                    fixed[name] = passive_rebalance(markets, bounds, execution, buffers, nas_weight, annual)
            samples.extend(daily.assign(strategy=name, rule=name, fold=fold, scenario=scenario)
                           for name, daily in fixed.items())
            samples.extend(fixed[name].assign(strategy=policy, rule=name, fold=fold, scenario=scenario)
                           for policy, name in chosen.items())

    ledger = pd.concat(samples, ignore_index=True)
    summary, by_fold = etf.aggregate(ledger, ["scenario", "strategy"])
    prior = pd.read_csv(prior_run / "portfolio_summary.csv").set_index(["scenario", "portfolio"])
    columns = ["cagr", "sharpe", "worst_fold_drawdown", "total_cost", "trades"]
    for strategy, previous in ((REFERENCE, "G80_513100_HOLD20"), ("G100", "G100")):
        old = prior.xs(previous, level="portfolio").loc[list(exp.SCENARIOS), columns]
        new = summary.loc[summary.strategy.eq(strategy)].set_index("scenario").loc[list(exp.SCENARIOS), columns]
        np.testing.assert_allclose(new, old, atol=1e-10)
    base = ledger.loc[ledger.scenario.eq("base")]
    pairs = [(REFERENCE, name) for name in [*grid, *controls, "TRAIN_CAGR", "TRAIN_DD15", "TRAIN_DD20", "TRAIN_DD25"]
             if name != REFERENCE]
    pairs.extend((f"PASSIVE_G{100 - n}_NAS{n}_INITIAL", f"PASSIVE_G{100 - n}_NAS{n}_ANNUAL")
                 for n in plan["annual_rebalance_controls_nasdaq_weights"])
    pivots = [part.pivot(index="date", columns="strategy", values="return") for _, part in base.groupby("fold")]
    rng = np.random.default_rng(robust.SEED)
    draws = [robust.block_indices(rng, len(part)) for part in pivots]
    ranges = []
    for control, candidate in pairs:
        point, distribution = robust.compare([part[[control, candidate]].to_numpy() for part in pivots], 0, 1, draws)
        lows, highs = np.quantile(distribution, [.025, .975], axis=0)
        ranges.extend({"control": control, "candidate": candidate, "metric": metric, "delta": value,
                       "lower_95": low, "upper_95": high}
                      for metric, value, low, high in zip(robust.STATISTICS, point, lows, highs))
    frozen = pd.DataFrame(frozen)
    checks = by_fold.merge(frozen, left_on=["fold", "strategy"], right_on=["fold", "policy"])
    checks["breached_drawdown_limit"] = checks.worst_fold_drawdown.lt(-checks.train_drawdown_limit_pct / 100)
    out.mkdir(parents=True, exist_ok=False)
    for name, frame in {"summary": summary, "by_fold": by_fold, "training_grid": pd.concat(training),
                        "frozen_choices": frozen, "risk_limit_validation": checks, "daily": ledger,
                        "paired_intervals": pd.DataFrame(ranges)}.items():
        frame.to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
    inputs += [registration, prior_run / "portfolio_summary.csv", Path(__file__),
               *(Path(module.__file__) for module in (etf, exp, budget, orders, robust, etf.weekly))]
    exp.save_json(out / "manifest.json", {"plan": plan, "scenarios": exp.SCENARIOS,
                  "files": [{"path": str(path.resolve()), "sha256": exp.hash_file(path)} for path in inputs]})
    print(summary.loc[summary.scenario.eq("base"), ["strategy", *columns]].round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("archive", "research", "registration", "prior-run", "out"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.research, args.registration, args.prior_run, args.out)
