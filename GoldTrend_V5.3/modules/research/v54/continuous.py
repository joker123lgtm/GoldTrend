"""Reproduce the continuous 2018–2026 GoldTrend research run from the archived rules."""

from pathlib import Path
import json
import sys
import numpy as np
import pandas as pd
import exchange_calendars as xc
import equal_exposure as exp
import etf_strategy_walkforward as etf
import allocation_sweep as sweep
import arxiv_risk_momentum as momentum
import buy_budget_walkforward as budget
import core_satellite_study as core
import portfolio_risk_balance as risk
import preopen_risk_walkforward as preopen
import return_target_study as majority
import trend_vote_ablation as ablation
import weekly_vol_walkforward as weekly
from modules.strategies import gold_ma

PROJECT = Path(__file__).resolve().parents[3]
START, STOP = "2018-01-02", "2026-12-12"
TRAIN, CUTOFF = "2015-01-01", "2018-01-01"
G, N = sweep.GOLD, sweep.NASDAQ
INDEX = PROJECT / "modules/strategy_tables/rankings/weighted_20261209/ranking.csv"
EXPERIMENTS = PROJECT / "experiments"
CALENDAR = xc.get_calendar("XSHG", start="2013-07-29").sessions_in_range("2013-07-29", "2026-12-11")
SESSIONS = CALENDAR[CALENDAR >= START]
STATES = dict(
    up_low="低波上涨",
    up_high="高波上涨",
    range_low="低波震荡",
    range_high="高波震荡",
    down="趋势下跌",
    shock="极端冲击后",
)
EXTRAS = {
    "risk_budget": "动态风险预算",
    "budget_fixed": "匹配目标的固定缩仓",
    "equal_capital": "黄金与纳指各半",
    **{"half_" + k: v + "减半" for k, v in STATES.items()},
    "state_guard": "三状态减半",
    "state_guard_fixed": "状态实验固定缩仓",
    "ridge_guard": "岭回归负预测减半",
    "ridge_guard_fixed": "岭回归固定缩仓",
}


def plan(name):
    return json.loads((EXPERIMENTS / (name + ".json")).read_text(encoding="utf-8"))


ETF = plan("etf_strategy_20261208")
RISK = plan("portfolio_risk_balance_20261209")
ALLOC = plan("allocation_sweep_20261209")
MOM = plan("arxiv_risk_momentum_20261209")


def daily_data(data, base):
    cash = pd.read_csv(
        Path(__file__).with_name("dividends.csv"), parse_dates=["record_date", "ex_date", "payable_date"]
    )
    actions = pd.DataFrame(
        [
            ("513100", "split", "2022-01-13", "2022-01-14", 5.0),
            ("159934", "consolidation", "2025-09-19", "2025-09-22", 0.948126035),
        ],
        columns=[
            "symbol",
            "kind",
            "record_or_conversion_date",
            "first_affected_trade_date",
            "new_units_per_old",
        ],
    )
    for k in ("record_or_conversion_date", "first_affected_trade_date"):
        actions[k] = pd.to_datetime(actions[k])
    markets = {}
    for symbol in (G, "159934", "510300", N):
        bars = base.load_bars(data / (symbol + "_daily_unadjusted.csv")).loc[:"2026-12-11"]
        expected = CALENDAR
        if symbol == "159934":
            expected = CALENDAR[CALENDAR >= "2013-12-16"]
        if symbol == N:
            expected = CALENDAR.drop(pd.Timestamp("2022-01-13"))
        if not bars.index.equals(expected) or (bars.volume <= 0).any():
            raise ValueError(f"Check the raw data and sessions for {symbol}")
        market = etf.Market.load(
            bars, CALENDAR, actions[actions.symbol.eq(symbol)], cash if symbol == "510300" else cash.iloc[:0]
        )
        if market.bars.signal_close.pct_change().abs().max() > 0.11:
            raise ValueError(f"Check dividend and split history for {symbol}")
        markets[symbol] = market
    etf.verify_events(markets)
    return markets


def universe():
    table = pd.read_csv(INDEX)
    if list(table["rank"]) != list(range(1, 94)) or table.duplicated(["source", "key"]).any():
        raise ValueError("Invalid ranked archive")
    table["strategy"] = table["rank"].map("S{:02d}".format)
    return table.rename(columns={"rank": "archive_rank"})[
        ["strategy", "archive_rank", "name", "assets", "source", "key"]
    ]


def classify(close):
    r = np.log(close).diff()
    daily_risk = r.rolling(20).std()
    normal = daily_risk.shift().rolling(252).median()
    move = r.rolling(60).sum()
    threshold = np.sqrt(60) * r.rolling(60).std()
    high = daily_risk > normal
    states = pd.Series("range_low", index=close.index)
    states.loc[high] = "range_high"
    states.loc[(move > threshold) & ~high] = "up_low"
    states.loc[(move > threshold) & high] = "up_high"
    states.loc[move < -threshold] = "down"
    states.loc[r < -2.5 * daily_risk.shift()] = "shock"
    return states.where(normal.notna() & threshold.notna())


def ridge(bars):
    gap = np.log(bars.open / bars.close.shift())
    intra = np.log(bars.close / bars.open)
    volume = np.log(bars.volume / bars.volume.shift().rolling(20).median())
    features = pd.DataFrame(
        {
            "gap": gap,
            "intra": intra,
            "volume": volume,
            "reversal": gap * intra,
            "asymmetry": intra.clip(upper=0) ** 2,
            "volume_move": volume * intra,
        }
    )
    train = bars.loc[bars.index < CUTOFF]
    label = train.open.shift(-2) / train.open.shift(-1) - 1
    sample = features.join(label.rename("y")).loc[TRAIN:].dropna()
    if len(sample) < 252 or sample.index[-1] != train.index[-3]:
        raise ValueError("Check forward label alignment")
    x = sample[features.columns]
    scaled = (features - x.mean()) / x.std().replace(0, 1.0)
    design = scaled.loc[x.index].to_numpy()
    beta = np.linalg.solve(
        design.T @ design + len(x) * np.eye(design.shape[1]), design.T @ (sample.y - sample.y.mean())
    )
    return scaled @ beta + sample.y.mean()


def overlays(bars, baseline):
    state = classify(bars.close)
    results = {f"half_{key}": baseline.where(state.ne(key), baseline * 0.5) for key in STATES}
    results["state_guard"] = baseline.where(~state.isin(["range_high", "down", "shock"]), baseline * 0.5)
    results["ridge_guard"] = baseline.where(ridge(bars) >= 0, baseline * 0.5)
    train = (baseline.index >= TRAIN) & (baseline.index < CUTOFF)
    for name in ("state_guard", "ridge_guard"):
        results[name + "_fixed"] = baseline * (results[name][train].sum() / baseline[train].sum())
    return results


def gold_rules(bars, base, lab, uplift):
    raw = base.build_signals(bars)
    pairs = [f"MA{a}_{b}" for a, b in base.PAIRS_V50]
    _, votes = ablation.build_signals(bars, base, pairs, pairs[::2])
    common = preopen.build_targets(bars, base, lab)
    rules = {
        **dict(common),
        **dict(lab.add_candidates(bars)),
        **dict(raw),
        **{f"weekly_{name}": votes[name] for name in pairs},
        ablation.THREE: votes[ablation.THREE],
        "three_pre_cap": votes.three_pre_cap,
        majority.HIGH_PARTICIPATION: majority.signal(bars, base),
        "J_core50_plus_weekly": 0.5 + 0.5 * common[weekly.WEEKLY],
        core.PASSIVE: raw.buy_hold,
    }
    train = bars.loc[bars.index < CUTOFF]
    m = exp.Market.from_bars(train)

    def exposure(series):
        ledger, _ = budget.simulate(
            m, series.loc[train.index], (TRAIN, CUTOFF), exp.SCENARIOS["base"], uplift
        )
        return ledger.exposure.mean()

    factors = {}
    for name, src, target in [
        ("B_V5_0_fixed_scale", "A_V5_0", weekly.DAILY),
        ("E_votes_fixed_scale", "votes", weekly.DAILY),
        (preopen.MATCHED, weekly.WEEKLY, preopen.ASYMMETRIC),
    ]:
        desired = exposure(rules[target])
        trials = [(abs(exposure(rules[src] * (k / 100)) - desired), -k) for k in range(101)]
        factors[name] = -min(trials)[1] / 100
        rules[name] = rules[src] * factors[name]
    subset = pd.DataFrame({k: rules[k].loc[train.index] for k in (weekly.WEEKLY, "three_pre_cap")})
    selected, _ = ablation.select_exposure(subset, m, CUTOFF, uplift)
    factors[ablation.MATCHED] = selected["k"]
    rules[ablation.MATCHED] = (rules["three_pre_cap"] * selected["k"]).clip(upper=1.0)
    return rules, factors


def pair(weight, rule):
    return ((G, "G", 100 - weight, False), (N, rule, weight, False))


def resolve(row, selected, risk_cases):
    source = row.source
    fields = dict(item.split("=", 1) for item in row.key.split(" / "))
    rule = fields.get("strategy")
    if "portfolio_risk_balance_" in source:
        return risk_cases[int(fields["weight"]), fields["rule"]]
    if "arxiv_risk_momentum_" in source:
        return pair(int(fields["weight"]), fields["rule"])
    if "allocation_sweep_" in source:
        if rule.startswith("PASSIVE_"):
            return ()
        grid, controls = sweep.allocations(ALLOC)
        return {**grid, **controls}[rule]
    if "etf_passive_capacity_" in source:
        return ((N, "HOLD", 100, False),)
    if "standalone_by_fold" in source:
        return ((fields["symbol"], rule, 100, rule == "HOLD"),)
    if "portfolio_by_fold" in source:
        _, symbol, label = fields["portfolio"].split("_")
        choice = {"TREND20": ETF["candidates"][symbol][0], "HOLD20": "HOLD", "SELECTED20": selected[symbol]}[
            label
        ]
        return ((G, "G", 80, False), (symbol, choice, 20, choice == "HOLD"))
    if "core_satellite_" in source:
        fraction, sat = core.PORTFOLIOS[fields["portfolio"]]
        pct = round(100 * fraction)
        return ((G, "G", pct, False), (G, sat, 100 - pct, sat == core.PASSIVE))
    if "trend_vote_ablation_" in source and rule.startswith("MA"):
        rule = "weekly_" + rule
    return ((G, rule, 100, rule == core.PASSIVE),)


def configure(markets, base, lab):
    bars = markets[G].bars
    shared = etf.gold_weights(bars, base)
    defaults = {k: etf.targets_for(k, m.bars.signal_close, shared, base) for k, m in markets.items()}
    frozen, _ = etf.selection(markets, defaults, ETF["candidates"], {"fit": (CUTOFF, None)}, TRAIN)
    selected = {s: frozen["fit", s, 20_000] for s in (N, sweep.CSI)}
    calendar = markets[G].calendar
    prices = pd.DataFrame({k: markets[k].bars.signal_close.reindex(calendar, method="ffill") for k in (G, N)})
    weights = pd.DataFrame({G: defaults[G]["G"], N: defaults[N][risk.NASDAQ_BASE].reindex(calendar).ffill()})
    forecast = risk.risk_forecast(prices, weights, RISK["nasdaq_weights_pct"], RISK["lookback"])
    risk_cases, scaled, buffers, calibration = risk.configure(
        markets, defaults, forecast, weights, TRAIN, CUTOFF, RISK
    )
    signals = momentum.signals(markets[N].bars.signal_close, MOM)
    targets, _, fixed = momentum.configured(markets, defaults, signals, TRAIN, CUTOFF)
    for s in (G, N):
        targets[s] = {**targets[s], **scaled[s]}
    gold, factors = gold_rules(bars, base, lab, buffers[G])
    targets[G].update(gold)
    cases, passive = {}, {}
    for row in universe().itertuples():
        legs = resolve(row, selected, risk_cases)
        if legs:
            cases[row.strategy] = legs
        else:
            _, _, nas, mode = row.key.split("=", 1)[1].split("_")
            passive[row.strategy] = (int(nas[3:]), mode == "ANNUAL")
    extras = overlays(bars, gold["A_V5_0"])
    cases.update({k: ((G, k, 100, False),) for k in extras})
    targets[G].update(extras)
    sigma = prices.pct_change().rolling(60).std().apply(lambda s: weekly.weekly_volatility(s)[0])
    scales = sigma.rdiv(sigma.min(axis=1), axis=0).clip(upper=1)
    fixed_budget = {}
    for s in (G, N):
        idx = markets[s].bars.index
        capped = weights[s] * scales[s]
        trained = (calendar >= TRAIN) & (calendar < CUTOFF)
        scale = capped[trained].sum() / weights[s][trained].sum()
        fixed_budget[s] = scale
        targets[s]["risk_budget"] = capped.reindex(idx)
        targets[s]["budget_fixed"] = (weights[s] * scale).reindex(idx)
    for rule in ("risk_budget", "budget_fixed"):
        cases[rule] = ((G, rule, 50, False), (N, rule, 50, False))
    cases["equal_capital"] = pair(50, risk.NASDAQ_BASE)
    for name, legs in cases.items():
        if sum(leg[2] for leg in legs) != 100 or any(rule not in targets[s] for s, rule, _, _ in legs):
            raise ValueError(f"Unresolved allocation: {name}")
    return (
        cases,
        passive,
        targets,
        buffers,
        dict(
            train_end_exclusive=CUTOFF,
            satellite_selection=selected,
            risk=calibration,
            momentum_fixed=fixed,
            gold_factors=factors,
            q95=buffers,
            budget_fixed=fixed_budget,
            legs=cases,
            shared_accounts=passive,
        ),
    )


def ledgers(cases, passive, markets, targets, setup, buffers):
    regular = {}
    bounds = START, STOP
    for name, legs in cases.items():
        if len(set(leg[0] for leg in legs)) == len(legs):
            regular[name] = legs
            continue
        parts = []
        for symbol, rule, pct, once in legs:
            part = etf.simulate(
                markets[symbol],
                targets[symbol][rule],
                bounds,
                setup,
                buffers[symbol],
                exp.CAPITAL * pct / 100,
                passive=once,
            )
            parts.append(part.assign(trade_count=part.filled.ne(0).astype(int)))
        if (sum(p.planned.abs() for p in parts) > parts[0].capacity).any():
            raise ValueError("Order exceeds the shared ETF capacity")
        yield name, etf.combine(*parts, exp.CAPITAL)
    yield from sweep.sleeve_runs(regular, markets, targets, bounds, setup, buffers)
    for name, (weight, annual) in passive.items():
        yield name, sweep.passive_rebalance(markets, bounds, setup, buffers, weight, annual)


def simulate(data, out):
    out.mkdir(exist_ok=False, parents=True)
    base = gold_ma.reference(PROJECT.parent / "references/v52")
    import research_v52_strategy_lab as lab

    markets = daily_data(data, base)
    cases, passive, targets, buffers, fit = configure(markets, base, lab)
    frozen = EXPERIMENTS / "v54_continuous_fit.json"
    if frozen.exists() and json.loads(json.dumps(fit)) != json.loads(frozen.read_text(encoding="utf-8")):
        raise ValueError("Unexpected calibration")
    exp.save_json(out / "fits.json", fit)
    rows = []
    for scenario, setup in exp.SCENARIOS.items():
        curves = {}
        for code, daily in ledgers(cases, passive, markets, targets, setup, buffers):
            if code in curves or not pd.DatetimeIndex(daily.date).equals(SESSIONS):
                raise ValueError(f"Unaligned or duplicate case {code}")
            r = daily.set_index("date")["return"]
            if not np.isfinite(r).all() or (r <= -1).any():
                raise ValueError(f"Invalid returns for {code}")
            np.testing.assert_allclose((1 + r).cumprod() * exp.CAPITAL, daily.equity, rtol=1e-11, atol=1e-7)
            curves[code] = r
            stats = etf.describe(daily)
            stats["drawdown"] = stats.pop("worst_fold_drawdown")
            rows.append(dict(strategy=code, scenario=scenario, end_equity=daily.equity.iloc[-1], **stats))
        if len(curves) != 106 or set(curves) != cases.keys() | passive.keys():
            raise ValueError("Unexpected strategy universe")
        pd.DataFrame(curves).to_csv(out / f"returns_{scenario}.csv", index_label="date")
        print(scenario, len(curves), flush=True)
    pd.DataFrame(rows).to_csv(out / "details.csv", index=False)


if __name__ == "__main__":
    simulate(Path(sys.argv[1]), Path(sys.argv[2]))
