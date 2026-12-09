# -*- coding: utf-8 -*-
"""
GoldTrend V5.2 趋势恢复机制对照实验：A / B / C

A：原始 MA50/MA200 状态机（基准）
B：在熊市中增加 MA50 连续5日站上后的20%试探仓
C：分级恢复：MA50 -> 20%，MA200 -> 40%，MA50>MA200且收盘在MA200上 -> 60%

统一约定：
- 518880 ETF 日线
- t日收盘产生信号，t+1日开盘执行
- 初始资金10万元
- 100份整数倍
- 佣金万1.5，最低5元；滑点万2
- 核心牛市仓位60%，预警30%，熊市0%
- 波段层沿用V5.2 ATR阶梯，只有完整牛市阶段启用，最高40%
- 不连接券商，不会真实下单

运行：
python v52_reentry_experiment.py --csv ..\\518880_daily.csv --out reentry_output

依赖：
pip install pandas numpy
"""

from __future__ import annotations
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

INITIAL_CASH = 100_000.0
LOT_SIZE = 100
COMMISSION_RATE = 0.00015
MIN_COMMISSION = 5.0
SLIPPAGE_RATE = 0.0002
REBALANCE_BAND = 0.02
TRADING_DAYS = 252

MA_FAST = 50
MA_SLOW = 200
CONFIRM_DAYS = 5
EMA_PERIOD = 20
ATR_PERIOD = 14

CORE_BULL = 0.60
CORE_CAUTION = 0.30
CORE_BEAR = 0.00
PROBE_WEIGHT = 0.20
RECOVERY_WEIGHT = 0.40
MAX_SWING = 0.40


def load_data(path: str) -> pd.DataFrame:
    d = pd.read_csv(path)
    d.columns = [str(c).strip().lower() for c in d.columns]
    required = ["date", "open", "high", "low", "close"]
    missing = [c for c in required if c not in d.columns]
    if missing:
        raise ValueError(f"CSV缺少字段：{missing}")
    d["date"] = pd.to_datetime(d["date"], errors="coerce")
    for c in ["open", "high", "low", "close"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=required).sort_values("date")
    d = d.drop_duplicates("date", keep="last").set_index("date")
    if d.empty or (d[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("行情数据为空或存在非正价格")
    return d


def add_indicators(d: pd.DataFrame) -> pd.DataFrame:
    x = d.copy()
    c, h, l = x.close, x.high, x.low
    prev = c.shift(1)
    x["ma50"] = c.rolling(MA_FAST, min_periods=MA_FAST).mean()
    x["ma200"] = c.rolling(MA_SLOW, min_periods=MA_SLOW).mean()
    x["ema20"] = c.ewm(span=EMA_PERIOD, adjust=False, min_periods=EMA_PERIOD).mean()
    tr = pd.concat([h-l, (h-prev).abs(), (l-prev).abs()], axis=1).max(axis=1)
    x["atr14"] = tr.rolling(ATR_PERIOD, min_periods=ATR_PERIOD).mean()
    x["z_atr"] = (c-x["ema20"]) / x["atr14"].replace(0, np.nan)
    return x


def confirmed(cond: pd.Series, n: int = CONFIRM_DAYS) -> pd.Series:
    return cond.fillna(False).astype(int).rolling(n, min_periods=n).sum().eq(n)


def add_common_conditions(x: pd.DataFrame) -> pd.DataFrame:
    y = x.copy()
    y["below200_5"] = confirmed(y.close < y.ma200)
    y["above200_5"] = confirmed(y.close > y.ma200)
    y["bear_confirm_5"] = confirmed((y.close < y.ma200) & (y.ma50 < y.ma200))
    y["bull_confirm_5"] = confirmed((y.close > y.ma200) & (y.ma50 > y.ma200))
    y["above50_5"] = confirmed(y.close > y.ma50)
    y["below50_5"] = confirmed(y.close < y.ma50)
    y["above200_and_ma50_below"] = confirmed((y.close > y.ma200) & (y.ma50 < y.ma200))
    y["below200_while_above50"] = confirmed((y.close < y.ma200) & (y.close > y.ma50))
    return y


def swing_weight(z: float) -> float:
    if pd.isna(z):
        return 0.0
    if z <= -2:
        return 0.40
    if z <= -1:
        return 0.30
    if z <= 0:
        return 0.20
    if z <= 1:
        return 0.10
    return 0.0


def build_targets(x: pd.DataFrame, variant: str) -> pd.DataFrame:
    """
    A: 原始状态机。
    B: 熊市中 close>MA50 连续5日 -> 20%试探；
       若试探后 close<MA50 连续5日则退出；
       若达到原始牛市确认条件，则进入牛市60%。
    C: 熊市分级恢复：
       close>MA50 连续5日 -> 20%；
       close>MA200 连续5日 -> 40%；
       close>MA200 且 MA50>MA200 连续5日 -> 牛市60%；
       20%阶段跌回MA50下方5日 -> 0%；
       40%阶段跌回MA200下方5日：若仍在MA50上方则退回20%，否则0%。
    牛市/预警的退出沿用原始机制，预警满足熊市确认则转熊市。
    """
    if variant not in {"A", "B", "C"}:
        raise ValueError("variant必须是A、B或C")

    y = x.copy()
    state = "BEAR"
    states, cores = [], []

    for i in range(len(y)):
        r = y.iloc[i]
        if pd.isna(r.ma50) or pd.isna(r.ma200) or pd.isna(r.ema20) or pd.isna(r.atr14):
            states.append("WARMUP")
            cores.append(0.0)
            continue

        above50 = bool(r.above50_5)
        below50 = bool(r.below50_5)
        above200 = bool(r.above200_5)
        below200 = bool(r.below200_5)
        bull_confirm = bool(r.bull_confirm_5)
        bear_confirm = bool(r.bear_confirm_5)

        if state == "BULL":
            if below200:
                state = "CAUTION"

        elif state == "CAUTION":
            if bear_confirm:
                state = "BEAR"
            elif bull_confirm:
                state = "BULL"

        else:  # 熊市或分级恢复阶段
            if variant == "A":
                if above200:
                    state = "CAUTION"
                    if bull_confirm:
                        state = "BULL"

            elif variant == "B":
                if state == "BEAR" and above50:
                    state = "PROBE"
                elif state == "PROBE":
                    if below50:
                        state = "BEAR"
                    elif bull_confirm:
                        state = "BULL"
                    elif above200:
                        state = "CAUTION"

            elif variant == "C":
                if state == "BEAR":
                    if above50:
                        state = "PROBE"
                elif state == "PROBE":
                    if below50:
                        state = "BEAR"
                    elif above200:
                        state = "RECOVERY"
                elif state == "RECOVERY":
                    if below200:
                        if above50:
                            state = "PROBE"
                        else:
                            state = "BEAR"
                    elif bull_confirm:
                        state = "BULL"

        if state == "BULL":
            core = CORE_BULL
            regime = "牛市"
        elif state == "CAUTION":
            core = CORE_CAUTION
            regime = "预警"
        elif state == "PROBE":
            core = PROBE_WEIGHT
            regime = "试探"
        elif state == "RECOVERY":
            core = RECOVERY_WEIGHT
            regime = "恢复"
        else:
            core = CORE_BEAR
            regime = "熊市"

        states.append(regime)
        cores.append(core)

    y["regime_name"] = states
    y["core_target"] = cores

    # 为保证A/B/C比较聚焦趋势恢复，波段层仅在完整牛市启用，规则完全相同。
    raw_swing = y["z_atr"].map(swing_weight)
    y["swing_target"] = np.where(y["regime_name"] == "牛市", raw_swing, 0.0)
    y["target_weight"] = (y["core_target"] + y["swing_target"]).clip(0, 1)
    return y


def fee(gross: float) -> float:
    return max(MIN_COMMISSION, gross * COMMISSION_RATE) if gross > 0 else 0.0


def lot_floor(q: float) -> int:
    return max(0, int(q) // LOT_SIZE * LOT_SIZE)


def backtest(y: pd.DataFrame, initial_cash: float):
    cash, shares = float(initial_cash), 0
    ledger_rows, trade_rows = [], []

    for i in range(len(y)):
        r = y.iloc[i]
        date = y.index[i]
        close = float(r.close)
        equity = cash + shares * close

        ledger_rows.append({
            "date": date,
            "cash": cash,
            "shares": shares,
            "close": close,
            "equity": equity,
            "exposure": shares * close / equity if equity else 0.0,
            "core_target": float(r.core_target),
            "swing_target": float(r.swing_target),
            "target_weight": float(r.target_weight),
            "regime_name": r.regime_name,
            "z_atr": r.z_atr,
        })

        if i == len(y)-1:
            continue

        nr = y.iloc[i+1]
        exec_date, open_price = y.index[i+1], float(nr.open)
        equity_open = cash + shares * open_price
        target_value = equity_open * float(r.target_weight)
        target_shares = lot_floor(target_value / open_price)
        delta = target_shares - shares

        if delta == 0 or abs(delta) * open_price < equity_open * REBALANCE_BAND:
            continue

        if delta > 0:
            fill = open_price * (1 + SLIPPAGE_RATE)
            qty = min(delta, lot_floor(cash / (fill * (1 + COMMISSION_RATE))))
            qty = lot_floor(qty)
            while qty > 0 and qty * fill + fee(qty * fill) > cash:
                qty -= LOT_SIZE
            if qty:
                gross = qty * fill
                commission = fee(gross)
                slip_cost = qty * (fill-open_price)
                cash -= gross + commission
                shares += qty
                trade_rows.append({
                    "date": exec_date, "signal_date": date, "side": "BUY",
                    "quantity": qty, "reference_price": open_price,
                    "fill_price": fill, "fee": commission,
                    "slippage_cost": slip_cost, "total_cost": commission+slip_cost,
                    "target_weight": float(r.target_weight),
                    "regime_name": r.regime_name,
                })
        else:
            qty = lot_floor(min(-delta, shares))
            if qty:
                fill = open_price * (1-SLIPPAGE_RATE)
                gross = qty * fill
                commission = fee(gross)
                slip_cost = qty * (open_price-fill)
                cash += gross - commission
                shares -= qty
                trade_rows.append({
                    "date": exec_date, "signal_date": date, "side": "SELL",
                    "quantity": qty, "reference_price": open_price,
                    "fill_price": fill, "fee": commission,
                    "slippage_cost": slip_cost, "total_cost": commission+slip_cost,
                    "target_weight": float(r.target_weight),
                    "regime_name": r.regime_name,
                })

    ledger = pd.DataFrame(ledger_rows).set_index("date")
    trades = pd.DataFrame(trade_rows)
    return ledger, trades


def buy_hold(bars: pd.DataFrame, initial_cash: float):
    cash = float(initial_cash)
    first_open = float(bars.open.iloc[0])
    fill = first_open * (1+SLIPPAGE_RATE)
    qty = lot_floor(cash / (fill * (1+COMMISSION_RATE)))
    while qty > 0 and qty*fill + fee(qty*fill) > cash:
        qty -= LOT_SIZE
    gross = qty*fill
    commission = fee(gross)
    slip_cost = qty*(fill-first_open)
    cash -= gross+commission
    eq = cash + qty*bars.close
    ledger = pd.DataFrame({
        "cash": cash, "shares": qty, "close": bars.close,
        "equity": eq, "exposure": qty*bars.close/eq
    }, index=bars.index)
    trades = pd.DataFrame([{
        "date": bars.index[0], "signal_date": pd.NaT, "side": "BUY",
        "quantity": qty, "reference_price": first_open, "fill_price": fill,
        "fee": commission, "slippage_cost": slip_cost,
        "total_cost": commission+slip_cost, "target_weight": 1.0,
        "regime_name": "买入持有"
    }])
    return ledger, trades


def metrics(ledger: pd.DataFrame, trades: pd.DataFrame, initial_cash: float):
    eq = ledger.equity.astype(float)
    # 以共同回测起点的初始现金为收益基准，避免把第一天涨跌从收益中剔除。
    total = eq.iloc[-1]/initial_cash - 1
    days = (eq.index[-1]-eq.index[0]).days
    years = days/365.25
    cagr = (eq.iloc[-1]/initial_cash)**(1/years)-1 if years > 0 else np.nan

    # 把初始资金作为净值曲线首个点，纳入第一日回撤计算。
    dd_curve = pd.concat([
        pd.Series([initial_cash], index=[eq.index[0]-pd.Timedelta(days=1)]),
        eq
    ])
    dd = dd_curve/dd_curve.cummax()-1
    rets = pd.concat([
        pd.Series([initial_cash], index=[eq.index[0]-pd.Timedelta(days=1)]),
        eq
    ]).pct_change().dropna()
    std = rets.std(ddof=1)
    sharpe = rets.mean()/std*np.sqrt(TRADING_DAYS) if std and not np.isnan(std) else np.nan
    vol = std*np.sqrt(TRADING_DAYS) if not np.isnan(std) else np.nan
    mdd = dd.min()
    calmar = cagr/abs(mdd) if mdd < 0 else np.nan

    return {
        "start": str(eq.index[0].date()),
        "end": str(eq.index[-1].date()),
        "initial_cash": float(initial_cash),
        "final_equity": float(eq.iloc[-1]),
        "total_return": float(total),
        "cagr": float(cagr),
        "annualized_volatility": float(vol),
        "max_drawdown": float(mdd),
        "sharpe_rf0": float(sharpe),
        "calmar": float(calmar),
        "order_count": int(len(trades)),
        "buy_orders": int((trades.side=="BUY").sum()) if len(trades) else 0,
        "sell_orders": int((trades.side=="SELL").sum()) if len(trades) else 0,
        "total_cost": float(trades.total_cost.sum()) if len(trades) else 0.0,
        "average_exposure": float(ledger.exposure.mean()),
    }


def main():
    ap = argparse.ArgumentParser(description="V5.2 趋势恢复机制A/B/C对照实验")
    ap.add_argument("--csv", required=True)
    ap.add_argument("--out", default="reentry_output")
    ap.add_argument("--initial-cash", type=float, default=INITIAL_CASH)
    args = ap.parse_args()

    raw = load_data(args.csv)
    ind = add_common_conditions(add_indicators(raw))
    valid = ind[["ma50","ma200","ema20","atr14"]].notna().all(axis=1)
    if not valid.any():
        raise ValueError("数据不足，无法计算MA200/ATR指标")
    first_valid = valid[valid].index[0]
    pos = raw.index.get_loc(first_valid)
    if pos+1 >= len(raw):
        raise ValueError("指标预热后没有下一交易日")
    common_start = raw.index[pos+1]

    # 所有策略和买入持有都从同一开盘日开始。
    data_for_signal = ind.loc[first_valid:].copy()
    common_bars = raw.loc[common_start:].copy()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    result_summary = {
        "common_start": str(common_start.date()),
        "end": str(raw.index[-1].date()),
        "initial_cash": args.initial_cash,
        "variants": {},
        "buy_and_hold": {},
        "methodology": {
            "A": "原始MA50/MA200状态机",
            "B": "熊市中收盘价连续5日高于MA50，建立20%试探仓；跌回MA50下方5日则退出",
            "C": "分级恢复：MA50上方5日20%；MA200上方5日40%；MA50>MA200且收盘高于MA200连续5日60%",
            "execution": "t日收盘生成信号，t+1日开盘执行",
            "costs": "佣金万1.5、最低5元、滑点万2",
            "caveat": "规则是研究假设；A/B/C应在相同样本、成本和成交规则下比较，之后仍需样本外验证"
        }
    }

    for variant in ["A","B","C"]:
        targets = build_targets(data_for_signal, variant)
        ledger_all, trades_all = backtest(targets, args.initial_cash)
        ledger = ledger_all.loc[ledger_all.index >= common_start].copy()
        trades = trades_all[trades_all.date >= common_start].copy() if len(trades_all) else trades_all
        m = metrics(ledger, trades, args.initial_cash)
        result_summary["variants"][variant] = m

        targets.to_csv(out/f"signals_{variant}.csv", encoding="utf-8-sig")
        ledger.to_csv(out/f"equity_{variant}.csv", encoding="utf-8-sig")
        trades.to_csv(out/f"trades_{variant}.csv", index=False, encoding="utf-8-sig")

        regime = targets.loc[targets.index >= common_start, "regime_name"].value_counts(normalize=True)
        result_summary["variants"][variant]["regime_distribution"] = {
            str(k): float(v) for k,v in regime.items()
        }

    hold_ledger, hold_trades = buy_hold(common_bars, args.initial_cash)
    result_summary["buy_and_hold"] = metrics(hold_ledger, hold_trades, args.initial_cash)
    hold_ledger.to_csv(out/"equity_buy_hold.csv", encoding="utf-8-sig")
    hold_trades.to_csv(out/"trades_buy_hold.csv", index=False, encoding="utf-8-sig")

    # 汇总CSV便于Excel横向比较。
    rows = []
    for k,v in result_summary["variants"].items():
        rows.append({"strategy": k, **{a:b for a,b in v.items() if a!="regime_distribution"}})
    rows.append({"strategy":"BUY_HOLD", **result_summary["buy_and_hold"]})
    pd.DataFrame(rows).to_csv(out/"comparison.csv", index=False, encoding="utf-8-sig")

    (out/"summary.json").write_text(
        json.dumps(result_summary, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("===== 共同回测区间 =====")
    print(f"指标首次有效：{first_valid.date()}")
    print(f"共同评价起点：{common_start.date()} 至 {raw.index[-1].date()}")
    print("\n===== A/B/C 与买入持有对比 =====")
    display_cols = ["strategy","final_equity","total_return","cagr",
                    "max_drawdown","sharpe_rf0","calmar",
                    "order_count","total_cost","average_exposure"]
    print(pd.read_csv(out/"comparison.csv")[display_cols].to_string(index=False))
    print("\n===== 各版本市场状态分布 =====")
    for k,v in result_summary["variants"].items():
        print(k, v["regime_distribution"])
    print(f"\n完整结果已保存：{out.resolve()}")


if __name__ == "__main__":
    main()
