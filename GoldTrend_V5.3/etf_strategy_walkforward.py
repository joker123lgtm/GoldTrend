"""Evaluate ETF-specific, long-only rules with executable prices and corporate actions."""

import argparse
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_CEILING
import json
from pathlib import Path
import platform
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import preopen_risk_walkforward as preopen
import robustness_audit as robust
import weekly_vol_walkforward as weekly


@dataclass
class Market:
    bars: pd.DataFrame
    calendar: pd.DatetimeIndex
    ratios: dict
    splits: dict
    dividends: list

    @classmethod
    def load(cls, bars, calendar, actions, dividends):
        bars = bars.copy()
        ratios = {row.first_affected_trade_date: row.new_units_per_old for row in actions.itertuples()}
        splits = {row.record_or_conversion_date if row.kind == "split" else row.first_affected_trade_date:
                  (row.new_units_per_old, row.first_affected_trade_date) for row in actions.itertuples()}
        dividends = list(dividends.itertuples(index=False))
        cash_event = {row.ex_date: row.distribution_cny_per_unit for row in dividends}
        split_factor = pd.Series(ratios, dtype=float).reindex(bars.index, fill_value=1.)
        payout = pd.Series(cash_event, dtype=float).reindex(bars.index, fill_value=0.)
        unit_scale = split_factor.cumprod()
        prior = bars.close.shift().div(split_factor)
        bars["reference"] = prior - payout
        total_move = (bars.close + payout).div(prior)
        bars["signal_close"] = total_move.fillna(1.).cumprod() * bars.close.iloc[0]
        # Normalize lagged volume into the shares in use on the execution date.
        adv = (bars.volume / unit_scale).shift().rolling(exp.ADV_SESSIONS).mean()
        bars["capacity"] = (np.floor(adv * unit_scale * exp.PARTICIPATION).fillna(0) * exp.LOT).astype(int)
        calendar = calendar.intersection(bars.index.union(pd.DatetimeIndex(splits)))
        return cls(bars, calendar, ratios, splits, dividends)

    def uplift(self, start, cutoff):
        train = self.bars.loc[(self.bars.index >= start) & (self.bars.index < cutoff)]
        # Exclude the conversion sessions where the model does not open orders.
        gaps = train.open.div(train.reference).sub(1).drop(self.ratios.keys(), errors="ignore").dropna()
        return min(exp.PRICE_LIMIT, max(0., float(gaps.quantile(budget.GAP_QUANTILE))))


def converted(quantity, ratio):
    return int((Decimal(quantity) * Decimal(str(ratio))).to_integral_value(rounding=ROUND_CEILING))


def execute(cash, shares, weight, reference, open_price, capacity, fee, slip, uplift):
    order = preopen.plan_order(cash, shares, weight, reference, capacity, fee, slip)
    # A sell can contain all the remaining odd shares or none of them.
    if order.signed_shares == -capacity and order.capacity_limited and shares % exp.LOT:
        adjustment = exp.LOT - shares % exp.LOT if capacity else 0
        order = replace(order, signed_shares=order.signed_shares + adjustment)
    buy_limit = None
    if order.signed_shares > 0:
        order, _, buy_limit, _ = budget.reserve_buy(order, cash, fee, slip, uplift)
    status = preopen.opening_outcome(order, cash, open_price, fee, slip)
    if buy_limit is not None and open_price > buy_limit + 1e-9 and status != "price_limit_no_fill":
        status = "cash_limit_no_fill"
    planned = order.signed_shares
    return planned, planned if status == "proxy_fill" else 0, status


def simulate(market, weights, bounds, scenario, uplift, capital, *, passive=False):
    bars = market.bars
    dates = market.calendar[(market.calendar >= bounds[0]) & (market.calendar < bounds[1])]
    fee, slip, lag = scenario
    signal_index = bars.index.searchsorted(dates) - lag
    targets = weights.reindex(bars.index).to_numpy()[signal_index]
    signal_dates = bars.index[signal_index]
    if not len(dates) or (signal_index < 0).any() or not (signal_dates < dates).all():
        raise ValueError(f"Insufficient causal data for {bounds}")
    if not np.isfinite(targets).all() or not ((targets >= 0) & (targets <= 1)).all():
        raise ValueError(f"Invalid weights for {bounds}")
    by_record = {row.record_date: row for row in market.dividends}
    by_ex = {row.ex_date: row for row in market.dividends}
    closes = bars.close.reindex(dates, method="ffill")
    aligned = bars.reindex(dates)
    cash, shares, receivable = float(capital), 0, 0.
    booked, due, daily = {}, {}, []
    for date, bar, signal_date, target, mark in zip(dates, aligned.itertuples(), signal_dates, targets, closes):
        conversion, opened, recognized, paid = 0, False, 0., 0.
        if date in market.splits:
            ratio, affected = market.splits[date]
            after = converted(shares, ratio)
            conversion, shares = after - shares, after
            if date != affected:
                mark /= ratio
        if date in by_ex:
            row = by_ex[date]
            recognized = booked.pop(row.ex_date, 0.)
            due[row.payable_date] = recognized
            receivable += recognized

        planned, filled, fee_paid, slip_paid = 0, 0, 0., 0.
        open_price = bar.open
        if np.isnan(open_price):
            if date not in market.splits:
                raise ValueError(f"Unexpected missing bar on {date}")
            status = "suspended"
            open_price = mark
        elif date in market.ratios:
            status = "conversion_no_order"
        else:
            status, opened = "no_order", True
        opening_equity = cash + receivable + shares * open_price
        if opened and not (passive and shares):
            planned, filled, status = execute(cash, shares, target, bar.reference, open_price,
                                               int(bar.capacity), fee, slip, uplift)
            fee_paid, slip_paid = preopen.charges(filled, open_price, fee, slip)
            cash -= filled * open_price + fee_paid + slip_paid
            shares += filled
        if date in by_record:
            row = by_record[date]
            booked[row.ex_date] = shares * row.distribution_cny_per_unit
        if date in due:
            paid = due.pop(date)
            cash += paid
            receivable -= paid
        capacity = int(bar.capacity) if np.isfinite(bar.capacity) else 0
        if (cash < -1e-6 or shares < 0 or receivable < -1e-6 or abs(planned) > capacity
                or (filled > 0 and filled % exp.LOT)):
            raise RuntimeError(f"Account constraint failed on {date}")
        daily.append((date, signal_date, target, opening_equity, cash + receivable + shares * mark,
                      cash, receivable, shares, shares * mark, planned, filled, bar.open, bar.reference,
                      capacity, status, abs(filled) * open_price, fee_paid, slip_paid,
                      recognized, paid, conversion))
    ledger = pd.DataFrame(daily, columns=[
        "date", "signal_date", "target_weight", "opening_equity", "equity", "cash", "receivable",
        "shares", "position_value", "planned", "filled", "raw_open", "reference", "capacity", "status",
        "traded_notional", "commission", "slippage", "dividend_receivable_added", "dividend_paid",
        "share_conversion",
    ])
    return with_daily_metrics(ledger, capital)


def with_daily_metrics(daily, capital):
    equity = daily.equity.to_numpy()
    daily["return"] = equity / np.r_[capital, equity[:-1]] - 1
    daily["exposure"] = daily.position_value / daily.equity
    daily["turnover"] = daily.traded_notional / daily.opening_equity
    daily["total_cost"] = daily.commission + daily.slippage
    return daily


def gold_weights(source, base):
    signals = base.build_signals(source)
    vol, _ = weekly.weekly_volatility(signals.vol60)
    g = (signals.v50_votes * .12 / vol).clip(upper=1)
    return {"G": g, "A": signals.V5_0_ensemble, "CORE50_G": .5 + .5 * g}


def targets_for(symbol, close, shared_gold, base):
    weights = {"HOLD": pd.Series(1., index=close.index)}
    if symbol in ("518880", "159934"):
        weights.update({key: series.reindex(close.index) for key, series in shared_gold.items()})
        if symbol == "159934":
            weights["G_LOCAL"] = gold_weights(close.to_frame("close"), base)["G"]
    elif symbol == "510300":
        for window in (20, 200):
            ma = close.rolling(window).mean()
            weights[f"SMA{window}"] = close.gt(ma).astype(float).where(ma.notna())
        weights["CORE50_SMA200"] = .5 + .5 * weights["SMA200"]
    elif symbol == "513100":
        past = close.shift(252)
        trend = close.gt(past).astype(float).where(past.notna())
        volatility = close.pct_change().rolling(60).std() * np.sqrt(exp.ANNUAL_SESSIONS)
        vol, _ = weekly.weekly_volatility(volatility)
        weights.update({"MOM252": trend, "CORE50_MOM252": .5 + .5 * trend,
                        "CORE50_MOM252_VOL15": .5 + .5 * trend * (.15 / vol).clip(upper=1)})
    return weights


def describe(daily):
    returns = daily["return"].to_numpy()
    growth = np.log1p(returns)
    curve = np.exp(np.r_[0., growth.cumsum()])
    std = returns.std(ddof=1)
    return {
        "sessions": len(daily), "net_return": curve[-1] - 1,
        "cagr": np.expm1(growth.mean() * exp.ANNUAL_SESSIONS),
        "sharpe": np.sqrt(exp.ANNUAL_SESSIONS) * returns.mean() / std if std > 0 else np.nan,
        "annual_volatility": std * np.sqrt(exp.ANNUAL_SESSIONS),
        "worst_fold_drawdown": (curve / np.maximum.accumulate(curve) - 1).min(),
        "annual_turnover": daily.turnover.mean() * exp.ANNUAL_SESSIONS,
        "average_exposure": daily.exposure.mean(), "commission": daily.commission.sum(),
        "slippage": daily.slippage.sum(), "total_cost": daily.total_cost.sum(),
        "trades": daily.trade_count.sum(),
    }


def combine(core, sat, capital):
    if not core.date.equals(sat.date):
        raise ValueError("Portfolio legs must share the same valuation dates")
    additive = ["opening_equity", "equity", "position_value", "traded_notional", "commission", "slippage"]
    daily = core[additive].add(sat[additive]).assign(
        date=core.date, core_equity=core.equity, satellite_equity=sat.equity,
        trade_count=core.trade_count + sat.trade_count,
        core_return=core["return"], satellite_return=sat["return"],
    )
    return with_daily_metrics(daily, capital)


def aggregate(daily, dimensions):
    fold_rows, totals = [], []
    for key, history in daily.groupby(dimensions, sort=False):
        labels = dict(zip(dimensions, key))
        folds = [{**labels, "fold": fold, **describe(part)}
                 for fold, part in history.groupby("fold", sort=False)]
        stats = describe(history)
        stats["chained_drawdown"] = stats["worst_fold_drawdown"]
        stats["worst_fold_drawdown"] = min(row["worst_fold_drawdown"] for row in folds)
        if "satellite_return" in history:
            pair = history[["core_return", "satellite_return"]].dropna()
            stats["sleeve_correlation"] = pair.corr().iloc[0, 1]
            pressure_threshold = pair.core_return.quantile(.1)
            pressure = pair.loc[pair.core_return.le(pressure_threshold)]
            stats["satellite_mean_on_core_bad_days"] = pressure.satellite_return.mean()
        fold_rows.extend(folds)
        totals.append({**labels, **stats})
    return pd.DataFrame(totals), pd.DataFrame(fold_rows)


def selection(markets, weights, candidates, folds, train_start):
    frozen, rows = {}, []
    for fold, (start, _) in folds.items():
        for symbol, market in markets.items():
            capital_levels = (100_000, 20_000) if symbol in ("510300", "513100") else (100_000,)
            uplift = market.uplift(train_start, start)
            for capital in capital_levels:
                evaluated = []
                for strategy in ("HOLD", *candidates[symbol]):
                    train = simulate(market, weights[symbol][strategy], (train_start, start),
                                     exp.SCENARIOS["base"], uplift, capital, passive=strategy == "HOLD")
                    train["trade_count"] = train.filled.ne(0).astype(int)
                    evaluated.append({"strategy": strategy, **describe(train)})
                hold, *active = evaluated
                eligible = [row for row in active if row["cagr"] > 0 and np.isfinite(row["sharpe"])
                            and row["worst_fold_drawdown"] >= hold["worst_fold_drawdown"]]
                winner = max(eligible, key=lambda row: row["sharpe"]) if eligible else active[0]
                frozen[fold, symbol, capital] = winner["strategy"]
                rows.extend({"fold": fold, "symbol": symbol, "capital": capital, "uplift": uplift,
                             "train_last_date": market.bars.index[market.bars.index < start][-1].date(),
                             "eligible": row in eligible, "selected": row is winner,
                             **row} for row in evaluated)
    return frozen, pd.DataFrame(rows)


def evaluate(markets, weights, candidates, folds, train_start, frozen):
    sleeves, portfolios = [], []
    for fold, bounds in folds.items():
        buffers = {symbol: market.uplift(train_start, bounds[0]) for symbol, market in markets.items()}
        for scenario, settings in exp.SCENARIOS.items():
            labels = {"fold": fold, "scenario": scenario}
            runs = {}
            for symbol, market in markets.items():
                for name in ("HOLD", *candidates[symbol]):
                    daily = simulate(market, weights[symbol][name], bounds, settings, buffers[symbol],
                                     exp.CAPITAL, passive=name == "HOLD")
                    daily["trade_count"] = daily.filled.ne(0).astype(int)
                    runs[symbol, name] = daily
                    sleeves.append(daily.assign(**labels, symbol=symbol, strategy=name, rule=name))
                chosen = frozen[fold, symbol, exp.CAPITAL]
                sleeves.append(runs[symbol, chosen].assign(**labels, symbol=symbol, strategy="SELECTED", rule=chosen))

            portfolios.append(runs["518880", "G"].assign(**labels, portfolio="G100", satellite_rule="CASH_NONE"))
            core = simulate(markets["518880"], weights["518880"]["G"], bounds, settings,
                            buffers["518880"], 80_000)
            core["trade_count"] = core.filled.ne(0).astype(int)
            for symbol in ("510300", "513100"):
                mappings = {"HOLD": "HOLD", "TREND": candidates[symbol][0],
                            "SELECTED": frozen[fold, symbol, 20_000]}
                saved = {}
                for name, rule in mappings.items():
                    if rule not in saved:
                        sat = simulate(markets[symbol], weights[symbol][rule], bounds, settings,
                                       buffers[symbol], 20_000, passive=rule == "HOLD")
                        sat["trade_count"] = sat.filled.ne(0).astype(int)
                        saved[rule] = combine(core, sat, exp.CAPITAL)
                    portfolios.append(saved[rule].assign(**labels, portfolio=f"G80_{symbol}_{name}20",
                                                          satellite_rule=rule))
    return pd.concat(sleeves, ignore_index=True), pd.concat(portfolios, ignore_index=True)


def intervals(sleeves, portfolios):
    shelves = sleeves.loc[sleeves.scenario.eq("base")]
    portfolio = portfolios.loc[portfolios.scenario.eq("base")]
    pairs = [(symbol, group, "strategy", "HOLD", "SELECTED")
             for symbol, group in shelves.groupby("symbol", sort=False)]
    gold = shelves.loc[shelves.strategy.eq("G") & shelves.symbol.isin(["518880", "159934"])]
    pairs.append(("gold_same_signal", gold, "symbol", "518880", "159934"))
    pairs.extend(("80_20_portfolio", portfolio, "portfolio", "G100", name)
                 for name in portfolio.portfolio.unique() if name != "G100")
    display_names = ("cagr", "sharpe", "worst_fold_drawdown")
    rows = []
    for family, case, dim, control, candidate in pairs:
        matched = case.pivot(index=["fold", "date"], columns=dim, values="return")[[control, candidate]]
        if matched.isna().any().any():
            raise ValueError(f"Unpaired return dates for {family}")
        groups = [fold.to_numpy() for _, fold in matched.groupby(level="fold", sort=True)]
        rng = np.random.default_rng(robust.SEED)
        draws = [robust.block_indices(rng, len(fold)) for fold in groups]
        point, dist = robust.compare(groups, 0, 1, draws)
        quantiles = np.nanquantile(dist, [.025, .975], axis=0)
        rows.extend({"family": family, "control": control, "candidate": candidate, "metric": metric,
                     "difference": point[i], "lower_95": quantiles[0, i], "upper_95": quantiles[1, i]}
                    for i, metric in enumerate(display_names))
    return pd.DataFrame(rows)


def verify_events(markets):
    checks = []
    for symbol, (start, end) in {"513100": ("2022-01-04", "2022-02-01"),
                                 "159934": ("2025-09-01", "2025-10-01"),
                                 "510300": ("2023-01-03", "2023-02-01")}.items():
        market = markets[symbol]
        daily = simulate(market, pd.Series(1., index=market.bars.index), (start, end), exp.SCENARIOS["base"],
                         market.uplift("2015-01-01", start), exp.CAPITAL, passive=True).set_index("date")
        assert daily.filled.gt(0).sum() == 1
        if symbol == "513100":
            value = daily.loc["2022-01-13"]
            assert value.status == "suspended" and value.filled == 0 and value["return"] == 0
            assert value.shares == daily.loc["2022-01-12", "shares"] * 5
            assert abs(daily.loc["2022-01-14", "return"]) < .10
        elif symbol == "159934":
            value = daily.loc["2025-09-22"]
            assert value.shares == converted(int(daily.loc["2025-09-19", "shares"]), .948126035)
            assert value.status == "conversion_no_order" and abs(value["return"]) < .10
        else:
            amount = daily.loc["2023-01-13", "shares"] * .064
            assert daily.loc["2023-01-16", "receivable"] == amount
            assert daily.loc["2023-01-19", "dividend_paid"] == amount and daily.loc["2023-01-19", "receivable"] == 0
        checks.append(daily.reset_index().assign(symbol=symbol))
    return pd.concat(checks, ignore_index=True)


def run(archive, research, registration, out):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    plan = json.loads(registration.read_text(encoding="utf-8"))
    candidates, folds, train_start = plan["candidates"], plan["folds"], plan["train_start"]
    symbols = list(candidates)
    quote_paths = {symbol: archive / "data" / f"{symbol}_daily_unadjusted.csv" for symbol in symbols}
    actions_path = archive / "quality/confirmed_corporate_actions.csv"
    div_path = archive / "quality/510300_cash_distributions_vendor_checked.csv"
    actions = pd.read_csv(actions_path, dtype={"symbol": str},
                          parse_dates=["first_affected_trade_date", "record_or_conversion_date"])
    dividends = pd.read_csv(div_path, dtype={"symbol": str}, parse_dates=["record_date", "ex_date", "payable_date"])
    archive_bars = {symbol: base.load_bars(quote_paths[symbol]) for symbol in symbols}
    frozen_path = research / "518880_daily.csv"
    frozen_gold = base.load_bars(frozen_path)
    assert archive_bars["518880"].index.equals(frozen_gold.index)
    markets = {symbol: Market.load(bars, frozen_gold.index, actions.loc[actions.symbol.eq(symbol)],
                                  dividends.loc[dividends.symbol.eq(symbol)]) for symbol, bars in archive_bars.items()}
    event_checks = verify_events(markets)

    cutoff = max(end for _, end in folds.values())
    frozen_gold = frozen_gold.loc[frozen_gold.index < cutoff]
    shared = gold_weights(frozen_gold, base)
    official = weekly.build_signals(frozen_gold, base, lab)
    np.testing.assert_allclose(shared["G"].loc[train_start:], official[weekly.WEEKLY].loc[train_start:], atol=1e-14)
    np.testing.assert_allclose(shared["A"].loc[train_start:], official["A_V5_0"].loc[train_start:], atol=1e-14)
    weights = {}
    for symbol, market in markets.items():
        close = market.bars.loc[market.bars.index < cutoff, "signal_close"]
        weights[symbol] = targets_for(symbol, close, shared, base)
        for start, _ in folds.values():
            prefix = close.loc[close.index < start]
            early = targets_for(symbol, prefix, gold_weights(frozen_gold.loc[frozen_gold.index < start], base), base)
            for strategy, signal in early.items():
                pd.testing.assert_series_equal(signal, weights[symbol][strategy].loc[prefix.index], check_exact=True)

    frozen, training = selection(markets, weights, candidates, folds, train_start)
    sleeves, portfolio = evaluate(markets, weights, candidates, folds, train_start, frozen)
    summary, by_fold = aggregate(sleeves, ["scenario", "symbol", "strategy"])
    p_summary, p_fold = aggregate(portfolio, ["scenario", "portfolio"])
    yearly = sleeves.loc[sleeves.scenario.eq("base")].assign(year=lambda frame: frame.date.dt.year)
    years = [{"symbol": symbol, "strategy": strategy, "year": year, **describe(group)}
             for (symbol, strategy, year), group in yearly.groupby(["symbol", "strategy", "year"], sort=False)]
    uncertainty = intervals(sleeves, portfolio)
    files = [registration, *quote_paths.values(), actions_path, div_path, frozen_path, Path(__file__),
             *(Path(module.__file__) for module in (base, lab, budget, exp, preopen, robust, weekly))]

    out.mkdir(parents=True, exist_ok=False)
    reports = {"standalone_summary": summary, "standalone_by_fold": by_fold,
               "standalone_by_year": pd.DataFrame(years), "portfolio_summary": p_summary,
               "portfolio_by_fold": p_fold, "training_selection": training, "paired_intervals": uncertainty,
               "standalone_daily": sleeves, "portfolio_daily": portfolio, "corporate_action_checks": event_checks}
    for name, table in reports.items():
        table.to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
    exp.save_json(out / "run_manifest.json", {
        "registration": plan, "scenarios": exp.SCENARIOS, "evaluation_end_exclusive": cutoff,
        "inputs_and_code": [{"path": str(file.resolve()), "sha256": exp.hash_file(file)} for file in files],
        "environment": {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__},
        "paired_intervals": {"block_length": robust.BLOCK_SESSIONS, "replicates": robust.REPLICATES,
                             "seed": robust.SEED, "scenario": "base"},
    })
    print(summary.loc[summary.scenario.eq("base"), ["symbol", "strategy", "cagr", "sharpe", "worst_fold_drawdown"]]
          .round(5).to_string(index=False))
    print(p_summary.loc[p_summary.scenario.eq("base"), ["portfolio", "cagr", "sharpe", "worst_fold_drawdown"]]
          .round(5).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--registration", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.archive, args.research, args.registration, args.out)
