# -*- coding: utf-8 -*-
"""
GoldTrend V5.2: Core + Swing (方案B，核心仓位60%)

研究脚本：不修改 V5.0，不连接券商，不会真实下单。
依赖：pandas、numpy
输入CSV至少需要 date/open/high/low/close 五列。
成交假设：t日收盘生成目标仓位，t+1日开盘成交。
"""

from __future__ import annotations
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


INITIAL_CASH = 100_000.0
CORE_WEIGHT = 0.60
CAUTION_CORE_WEIGHT = 0.30
MAX_SWING_WEIGHT = 0.40
LOT_SIZE = 100
COMMISSION_RATE = 0.00015
MIN_COMMISSION = 5.0
SLIPPAGE_RATE = 0.0002
REBALANCE_BAND = 0.02  # 目标仓位变化不足净值2%时不调仓


def load_bars(path: str) -> pd.DataFrame:
    d = pd.read_csv(path)
    d.columns = [str(c).strip().lower() for c in d.columns]
    required = ["date", "open", "high", "low", "close"]
    missing = [c for c in required if c not in d.columns]
    if missing:
        raise ValueError(f"CSV缺少必要字段: {missing}; 当前字段={list(d.columns)}")
    d["date"] = pd.to_datetime(d["date"])
    for c in ["open", "high", "low", "close"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=required).sort_values("date").drop_duplicates("date")
    d = d.set_index("date")
    if (d[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("OHLC存在非正价格")
    return d


def indicators(d: pd.DataFrame) -> pd.DataFrame:
    x = d.copy()
    c, h, l = x["close"], x["high"], x["low"]
    x["ma50"] = c.rolling(50, min_periods=50).mean()
    x["ma200"] = c.rolling(200, min_periods=200).mean()
    x["ema20"] = c.ewm(span=20, adjust=False, min_periods=20).mean()

    prev_close = c.shift(1)
    tr = pd.concat([
        h - l,
        (h - prev_close).abs(),
        (l - prev_close).abs()
    ], axis=1).max(axis=1)
    x["atr14"] = tr.rolling(14, min_periods=14).mean()
    x["z_atr"] = (c - x["ema20"]) / x["atr14"].replace(0, np.nan)
    return x


def consecutive(condition: pd.Series, n: int) -> pd.Series:
    """条件连续成立n天后才为True。"""
    return condition.fillna(False).astype(int).rolling(n, min_periods=n).sum().eq(n)


def build_targets(x: pd.DataFrame) -> pd.DataFrame:
    """
    状态机：
      BULL -> CAUTION: close < MA200 连续5日
      CAUTION -> BEAR: close < MA200 且 MA50 < MA200 连续5日
      BEAR -> CAUTION: close > MA200 连续5日
      CAUTION -> BULL: close > MA200 且 MA50 > MA200 连续5日

    所有判断仅使用当日收盘可得数据；目标仓位在下一交易日开盘执行。
    """
    y = x.copy()
    below200_5 = consecutive(y["close"] < y["ma200"], 5)
    above200_5 = consecutive(y["close"] > y["ma200"], 5)
    bear_confirm_5 = consecutive(
        (y["close"] < y["ma200"]) & (y["ma50"] < y["ma200"]), 5
    )
    bull_confirm_5 = consecutive(
        (y["close"] > y["ma200"]) & (y["ma50"] > y["ma200"]), 5
    )

    # 0=BEAR, 1=CAUTION, 2=BULL；样本起点默认防守状态。
    states = []
    state = 0
    for i in range(len(y)):
        if pd.isna(y["ma200"].iloc[i]) or pd.isna(y["ma50"].iloc[i]):
            states.append(0)
            continue

        if state == 2:
            if bool(below200_5.iloc[i]):
                state = 1
        elif state == 1:
            if bool(bear_confirm_5.iloc[i]):
                state = 0
            elif bool(bull_confirm_5.iloc[i]):
                state = 2
        else:  # BEAR
            if bool(above200_5.iloc[i]):
                state = 1
                if bool(bull_confirm_5.iloc[i]):
                    state = 2
        states.append(state)

    y["regime"] = states
    y["regime_name"] = y["regime"].map({0: "熊市", 1: "预警", 2: "牛市"})
    y["core_target"] = y["regime"].map({
        0: 0.0, 1: CAUTION_CORE_WEIGHT, 2: CORE_WEIGHT
    }).astype(float)

    # ATR阶梯只在牛市启用。Z越低，波段目标仓位越高。
    z = y["z_atr"]
    swing = np.select(
        [z <= -2.0, z <= -1.0, z <= 0.0, z <= 1.0],
        [0.40, 0.30, 0.20, 0.10],
        default=0.0
    )
    y["swing_target"] = np.where(y["regime"] == 2, swing, 0.0)
    y["target_weight"] = (y["core_target"] + y["swing_target"]).clip(0, 1)

    # 初始指标不足时不建立仓位。
    warm = y[["ma50", "ma200", "ema20", "atr14"]].notna().all(axis=1)
    y.loc[~warm, ["core_target", "swing_target", "target_weight"]] = 0.0
    return y


def calc_metrics(equity: pd.Series, exposure: pd.Series, trades: pd.DataFrame) -> dict:
    equity = equity.dropna()
    if len(equity) < 2:
        return {}
    daily = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    total_return = equity.iloc[-1] / equity.iloc[0] - 1
    cagr = (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1 if years > 0 else np.nan
    peak = equity.cummax()
    dd = equity / peak - 1
    vol = daily.std(ddof=1) * np.sqrt(252)
    sharpe = daily.mean() / daily.std(ddof=1) * np.sqrt(252) if daily.std(ddof=1) > 0 else np.nan
    mdd = dd.min()
    calmar = cagr / abs(mdd) if mdd < 0 else np.nan
    return {
        "start": str(equity.index[0].date()),
        "end": str(equity.index[-1].date()),
        "final_equity": float(equity.iloc[-1]),
        "total_return": float(total_return),
        "cagr": float(cagr),
        "annualized_volatility": float(vol),
        "max_drawdown": float(mdd),
        "sharpe_rf0": float(sharpe),
        "calmar": float(calmar),
        "trade_count": int(len(trades)),
        "total_cost": float(trades["cost"].sum()) if len(trades) else 0.0,
        "average_exposure": float(exposure.mean()),
    }


def run_backtest(y: pd.DataFrame, initial_cash: float = INITIAL_CASH):
    cash = float(initial_cash)
    shares = 0
    records, trades = [], []

    # signal at close[t] -> execute at open[t+1]
    for i in range(len(y)):
        row = y.iloc[i]
        date = y.index[i]
        next_row = y.iloc[i + 1] if i + 1 < len(y) else None

        # Mark current portfolio at today's close.
        equity_close = cash + shares * float(row["close"])
        records.append({
            "date": date,
            "cash": cash,
            "shares": shares,
            "close": float(row["close"]),
            "equity": equity_close,
            "core_target": float(row["core_target"]),
            "swing_target": float(row["swing_target"]),
            "target_weight": float(row["target_weight"]),
            "regime": row["regime_name"],
            "z_atr": row["z_atr"],
        })

        if next_row is None:
            break

        next_open = float(next_row["open"])
        # Estimate next-open portfolio equity using cash + existing shares at open.
        equity_open = cash + shares * next_open
        target_value = equity_open * float(row["target_weight"])
        target_shares = int((target_value / next_open) // LOT_SIZE) * LOT_SIZE
        delta = target_shares - shares

        # Avoid tiny rebalances; still respect full exits and regime target changes.
        trade_value_abs = abs(delta) * next_open
        if delta != 0 and trade_value_abs >= equity_open * REBALANCE_BAND:
            if delta > 0:
                fill = next_open * (1 + SLIPPAGE_RATE)
                affordable = int((cash / (fill * (1 + COMMISSION_RATE))) // LOT_SIZE) * LOT_SIZE
                qty = min(delta, affordable)
                qty = (qty // LOT_SIZE) * LOT_SIZE
                if qty > 0:
                    gross = qty * fill
                    fee = max(MIN_COMMISSION, gross * COMMISSION_RATE)
                    # Recheck minimum commission affordability.
                    while qty > 0 and gross + fee > cash:
                        qty -= LOT_SIZE
                        gross = qty * fill
                        fee = max(MIN_COMMISSION, gross * COMMISSION_RATE) if qty else 0.0
                    if qty > 0:
                        cash -= gross + fee
                        shares += qty
                        trades.append({
                            "date": next_row.name, "side": "BUY", "quantity": qty,
                            "reference_open": next_open, "fill_price": fill,
                            "gross": gross, "fee": fee, "slippage_cost": qty * (fill-next_open),
                            "cost": fee + qty * (fill-next_open),
                            "target_weight": float(row["target_weight"]),
                        })
            else:
                qty = min(-delta, shares)
                qty = (qty // LOT_SIZE) * LOT_SIZE
                if qty > 0:
                    fill = next_open * (1 - SLIPPAGE_RATE)
                    gross = qty * fill
                    fee = max(MIN_COMMISSION, gross * COMMISSION_RATE)
                    cash += gross - fee
                    shares -= qty
                    trades.append({
                        "date": next_row.name, "side": "SELL", "quantity": qty,
                        "reference_open": next_open, "fill_price": fill,
                        "gross": gross, "fee": fee, "slippage_cost": qty * (next_open-fill),
                        "cost": fee + qty * (next_open-fill),
                        "target_weight": float(row["target_weight"]),
                    })

    ledger = pd.DataFrame(records).set_index("date")
    trade_df = pd.DataFrame(trades)
    metrics = calc_metrics(ledger["equity"], ledger["equity"] * 0 + ledger["shares"] * ledger["close"] / ledger["equity"], trade_df)
    return metrics, ledger, trade_df


def run_buy_hold(d: pd.DataFrame, initial_cash: float = INITIAL_CASH):
    """买入并持有基准：首日开盘买入，按日收盘估值。"""
    cash = float(initial_cash)
    first_open = float(d["open"].iloc[0])
    fill = first_open * (1 + SLIPPAGE_RATE)
    qty = int((cash / (fill * (1 + COMMISSION_RATE))) // LOT_SIZE) * LOT_SIZE
    gross = qty * fill
    fee = max(MIN_COMMISSION, gross * COMMISSION_RATE)
    while qty > 0 and gross + fee > cash:
        qty -= LOT_SIZE
        gross = qty * fill
        fee = max(MIN_COMMISSION, gross * COMMISSION_RATE) if qty else 0.0
    cash -= gross + fee
    equity = cash + qty * d["close"]
    ledger = pd.DataFrame({"equity": equity, "cash": cash, "shares": qty}, index=d.index)
    return ledger


def main():
    ap = argparse.ArgumentParser(description="GoldTrend V5.2 核心持仓+波段交易研究回测")
    ap.add_argument("--csv", required=True, help="518880日线CSV路径")
    ap.add_argument("--out", default="v52_core_swing_output", help="输出目录")
    ap.add_argument("--initial-cash", type=float, default=INITIAL_CASH)
    args = ap.parse_args()

    raw = load_bars(args.csv)
    feat = indicators(raw)
    target = build_targets(feat)
    metrics, ledger, trades = run_backtest(target, args.initial_cash)
    # Fair comparison: Buy & Hold starts on the same first date when V5.2 indicators are ready.
    valid = target[["ma50", "ma200", "ema20", "atr14"]].notna().all(axis=1)
    if not valid.any():
        raise ValueError("数据长度不足，无法完成MA200/ATR指标预热")
    common_start = valid[valid].index[0]
    common_raw = raw.loc[common_start:].copy()
    hold = run_buy_hold(common_raw, args.initial_cash)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target.to_csv(out / "signals_and_targets.csv", encoding="utf-8-sig")
    ledger.to_csv(out / "equity_curve.csv", encoding="utf-8-sig")
    trades.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
    hold.to_csv(out / "buy_hold_equity.csv", encoding="utf-8-sig")

    hold_exposure = pd.Series(1.0, index=hold.index)
    hold_metrics = calc_metrics(hold["equity"], hold_exposure, pd.DataFrame())
    summary = {
        "strategy": "V5.2_Core60_Swing40_RegimeB_ATR",
        "parameters": {
            "core_bull": CORE_WEIGHT,
            "core_caution": CAUTION_CORE_WEIGHT,
            "core_bear": 0.0,
            "max_swing": MAX_SWING_WEIGHT,
            "ma_fast": 50,
            "ma_slow": 200,
            "regime_confirmation_days": 5,
            "ema_period": 20,
            "atr_period": 14,
            "atr_ladder": {"z_le_-2": 0.40, "z_le_-1": 0.30, "z_le_0": 0.20, "z_le_1": 0.10, "z_gt_1": 0.0},
            "lot_size": LOT_SIZE,
            "commission_rate": COMMISSION_RATE,
            "minimum_commission": MIN_COMMISSION,
            "slippage_rate": SLIPPAGE_RATE,
            "rebalance_band": REBALANCE_BAND,
            "execution": "signal at close t, execute at open t+1",
        },
        "v52": metrics,
        "buy_hold": hold_metrics,
        "common_comparison_start": str(common_start.date()),
        "note": "研究回测，不是实盘交易建议；V5.2与买入并持有基准从共同指标预热完成日开始比较；最后一个交易日信号不执行，因为没有下一交易日开盘价。"
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== V5.2 核心60% + 波段40% =====")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print("\n===== 买入并持有基准 =====")
    print(json.dumps(hold_metrics, ensure_ascii=False, indent=2))
    print(f"\n结果目录：{out.resolve()}")


if __name__ == "__main__":
    main()
