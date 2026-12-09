# -*- coding: utf-8 -*-
"""
GoldTrend V5.2：核心持仓 + 波段交易（方案B，核心仓位60%）

研究用途：仅进行历史模拟，不连接券商，不会真实下单。
交易规则：t日收盘后生成目标仓位，t+1日开盘执行。
依赖：pandas、numpy

运行示例：
python v52_core_swing.py --csv ..\518880_daily.csv --out output

输入CSV至少包含：
date, open, high, low, close
列名大小写不敏感；允许额外包含 volume、amount 等字段。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


# ============================================================
# 一、策略参数
# ============================================================

INITIAL_CASH = 100_000.0

# 核心仓位：牛市60%、预警30%、熊市0%
CORE_BULL_WEIGHT = 0.60
CORE_CAUTION_WEIGHT = 0.30
CORE_BEAR_WEIGHT = 0.00

# 波段仓位最高40%
MAX_SWING_WEIGHT = 0.40

# 趋势指标
MA_FAST_PERIOD = 50
MA_SLOW_PERIOD = 200
REGIME_CONFIRM_DAYS = 5

# 波段指标
EMA_PERIOD = 20
ATR_PERIOD = 14

# ATR偏离阶梯：Z=(Close-EMA20)/ATR14
# 注意：这是待检验的初始实验参数，不代表已优化参数。
ATR_LADDER = [
    (-2.0, 0.40),  # Z <= -2：波段仓位40%
    (-1.0, 0.30),  # -2 < Z <= -1：30%
    ( 0.0, 0.20),  # -1 < Z <=  0：20%
    ( 1.0, 0.10),  #  0 < Z <=  1：10%
]
ATR_DEFAULT_WEIGHT = 0.00

# 交易规则
LOT_SIZE = 100
COMMISSION_RATE = 0.00015       # 万1.5
MIN_COMMISSION = 5.0            # 单笔最低佣金
SLIPPAGE_RATE = 0.0002          # 万2
REBALANCE_BAND = 0.02           # 目标仓位变化不足净值2%时不调仓

TRADING_DAYS_PER_YEAR = 252


# ============================================================
# 二、数据读取与指标计算
# ============================================================

def load_bars(csv_path: str | Path) -> pd.DataFrame:
    """读取并规范化日线行情。"""
    d = pd.read_csv(csv_path)
    d.columns = [str(c).strip().lower() for c in d.columns]

    required = ["date", "open", "high", "low", "close"]
    missing = [c for c in required if c not in d.columns]
    if missing:
        raise ValueError(
            f"CSV缺少必要字段：{missing}\n"
            f"当前字段：{list(d.columns)}"
        )

    d["date"] = pd.to_datetime(d["date"], errors="coerce")
    for col in ["open", "high", "low", "close"]:
        d[col] = pd.to_numeric(d[col], errors="coerce")

    d = (
        d.dropna(subset=required)
         .sort_values("date")
         .drop_duplicates(subset=["date"], keep="last")
         .set_index("date")
    )

    if d.empty:
        raise ValueError("CSV没有可用行情数据。")

    if (d[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("OHLC数据中存在小于或等于0的价格。")

    invalid_ohlc = (
        (d["high"] < d[["open", "close", "low"]].max(axis=1))
        | (d["low"] > d[["open", "close"]].min(axis=1))
    )
    if invalid_ohlc.any():
        bad_dates = d.index[invalid_ohlc].strftime("%Y-%m-%d").tolist()[:10]
        raise ValueError(f"发现OHLC逻辑异常，示例日期：{bad_dates}")

    return d


def calculate_indicators(d: pd.DataFrame) -> pd.DataFrame:
    """计算趋势与波段指标，所有指标仅使用当日及之前数据。"""
    x = d.copy()
    close = x["close"]
    high = x["high"]
    low = x["low"]
    prev_close = close.shift(1)

    x["ma50"] = close.rolling(
        MA_FAST_PERIOD, min_periods=MA_FAST_PERIOD
    ).mean()

    x["ma200"] = close.rolling(
        MA_SLOW_PERIOD, min_periods=MA_SLOW_PERIOD
    ).mean()

    x["ema20"] = close.ewm(
        span=EMA_PERIOD, adjust=False, min_periods=EMA_PERIOD
    ).mean()

    true_range = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    x["tr"] = true_range
    x["atr14"] = true_range.rolling(
        ATR_PERIOD, min_periods=ATR_PERIOD
    ).mean()

    x["z_atr"] = (
        (close - x["ema20"]) / x["atr14"].replace(0, np.nan)
    )

    return x


# ============================================================
# 三、趋势状态机：牛市 / 预警 / 熊市
# ============================================================

def consecutive_true(condition: pd.Series, days: int) -> pd.Series:
    """判断条件是否连续成立指定交易日数。"""
    values = condition.fillna(False).astype(int)
    return values.rolling(days, min_periods=days).sum().eq(days)


def build_regime_and_targets(x: pd.DataFrame) -> pd.DataFrame:
    """
    方案B核心仓位状态机。

    状态定义：
      0 = 熊市：核心仓位0%
      1 = 预警：核心仓位30%
      2 = 牛市：核心仓位60%

    转换规则：
      牛市 -> 预警：
          Close连续5日低于MA200。

      预警 -> 熊市：
          Close低于MA200且MA50低于MA200，连续5日。

      熊市 -> 预警：
          Close连续5日高于MA200。

      预警 -> 牛市：
          Close高于MA200且MA50高于MA200，连续5日。

    为避免未来函数，状态只由当前日收盘及历史数据确定；
    目标仓位在下一交易日开盘执行。
    """
    y = x.copy()

    below_ma200_5 = consecutive_true(
        y["close"] < y["ma200"], REGIME_CONFIRM_DAYS
    )
    above_ma200_5 = consecutive_true(
        y["close"] > y["ma200"], REGIME_CONFIRM_DAYS
    )

    bear_confirm_5 = consecutive_true(
        (y["close"] < y["ma200"]) & (y["ma50"] < y["ma200"]),
        REGIME_CONFIRM_DAYS,
    )
    bull_confirm_5 = consecutive_true(
        (y["close"] > y["ma200"]) & (y["ma50"] > y["ma200"]),
        REGIME_CONFIRM_DAYS,
    )

    # 初始状态设为熊市，直到趋势恢复信号出现。
    state = 0
    states: list[int] = []

    for i in range(len(y)):
        ma_fast = y["ma50"].iloc[i]
        ma_slow = y["ma200"].iloc[i]

        # 指标尚未预热时保持防守状态。
        if pd.isna(ma_fast) or pd.isna(ma_slow):
            states.append(0)
            continue

        if state == 2:  # 牛市
            if bool(below_ma200_5.iloc[i]):
                state = 1

        elif state == 1:  # 预警
            if bool(bear_confirm_5.iloc[i]):
                state = 0
            elif bool(bull_confirm_5.iloc[i]):
                state = 2

        else:  # 熊市
            if bool(above_ma200_5.iloc[i]):
                state = 1
                if bool(bull_confirm_5.iloc[i]):
                    state = 2

        states.append(state)

    y["regime"] = states
    y["regime_name"] = y["regime"].map(
        {0: "熊市", 1: "预警", 2: "牛市"}
    )

    y["core_target"] = y["regime"].map(
        {
            0: CORE_BEAR_WEIGHT,
            1: CORE_CAUTION_WEIGHT,
            2: CORE_BULL_WEIGHT,
        }
    ).astype(float)

    # 波段层只在牛市状态下启用。
    z = y["z_atr"]
    swing_weights = np.select(
        [
            z <= -2.0,
            z <= -1.0,
            z <= 0.0,
            z <= 1.0,
        ],
        [
            0.40,
            0.30,
            0.20,
            0.10,
        ],
        default=ATR_DEFAULT_WEIGHT,
    )

    y["swing_target"] = np.where(
        y["regime"] == 2,
        np.minimum(swing_weights, MAX_SWING_WEIGHT),
        0.0,
    )

    y["target_weight"] = (
        y["core_target"] + y["swing_target"]
    ).clip(0.0, 1.0)

    # 指标不完整时，不允许建立仓位。
    warmup_valid = y[
        ["ma50", "ma200", "ema20", "atr14"]
    ].notna().all(axis=1)

    y.loc[
        ~warmup_valid,
        ["core_target", "swing_target", "target_weight"]
    ] = 0.0

    return y


# ============================================================
# 四、交易成本与成交数量
# ============================================================

def commission_for(gross_value: float) -> float:
    if gross_value <= 0:
        return 0.0
    return max(MIN_COMMISSION, gross_value * COMMISSION_RATE)


def floor_to_lot(shares: int | float) -> int:
    shares = max(0, int(shares))
    return (shares // LOT_SIZE) * LOT_SIZE


# ============================================================
# 五、模拟交易引擎
# ============================================================

def run_backtest(
    target_data: pd.DataFrame,
    initial_cash: float = INITIAL_CASH,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    收盘产生信号，下一交易日开盘执行。

    账本每日记录收盘后的现金、份额、净值。
    最后一个交易日信号没有下一日开盘价，因此不执行。
    """
    cash = float(initial_cash)
    shares = 0

    ledger_rows: list[dict] = []
    trade_rows: list[dict] = []

    for i in range(len(target_data)):
        row = target_data.iloc[i]
        current_date = target_data.index[i]

        # 当前日收盘估值（当前持仓来自此前交易日）。
        close_price = float(row["close"])
        equity_close = cash + shares * close_price

        ledger_rows.append(
            {
                "date": current_date,
                "cash": cash,
                "shares": shares,
                "close": close_price,
                "equity": equity_close,
                "core_target": float(row["core_target"]),
                "swing_target": float(row["swing_target"]),
                "target_weight": float(row["target_weight"]),
                "regime": row["regime_name"],
                "z_atr": row["z_atr"],
            }
        )

        # 没有下一交易日开盘价，不能执行当日信号。
        if i + 1 >= len(target_data):
            break

        next_row = target_data.iloc[i + 1]
        execution_date = target_data.index[i + 1]
        next_open = float(next_row["open"])

        # 用下一交易日开盘价估算执行前账户权益。
        equity_at_open = cash + shares * next_open
        target_value = equity_at_open * float(row["target_weight"])

        target_shares = floor_to_lot(target_value / next_open)
        delta_shares = target_shares - shares

        # 目标仓位变化太小时不调仓。
        order_value = abs(delta_shares) * next_open
        if (
            delta_shares == 0
            or order_value < equity_at_open * REBALANCE_BAND
        ):
            continue

        # ---------------- 买入 ----------------
        if delta_shares > 0:
            reference_price = next_open
            fill_price = reference_price * (1 + SLIPPAGE_RATE)

            affordable_shares = floor_to_lot(
                cash / (fill_price * (1 + COMMISSION_RATE))
            )
            quantity = min(delta_shares, affordable_shares)
            quantity = floor_to_lot(quantity)

            # 最低佣金可能使订单超出现金，逐手缩减。
            while quantity > 0:
                gross = quantity * fill_price
                fee = commission_for(gross)
                if gross + fee <= cash:
                    break
                quantity -= LOT_SIZE

            if quantity > 0:
                gross = quantity * fill_price
                fee = commission_for(gross)
                slippage_cost = quantity * (
                    fill_price - reference_price
                )
                cash -= gross + fee
                shares += quantity

                trade_rows.append(
                    {
                        "date": execution_date,
                        "side": "BUY",
                        "quantity": quantity,
                        "reference_price": reference_price,
                        "fill_price": fill_price,
                        "gross": gross,
                        "fee": fee,
                        "slippage_cost": slippage_cost,
                        "total_cost": fee + slippage_cost,
                        "target_weight": float(row["target_weight"]),
                        "signal_date": current_date,
                    }
                )

        # ---------------- 卖出 ----------------
        else:
            quantity = min(-delta_shares, shares)
            quantity = floor_to_lot(quantity)

            if quantity > 0:
                reference_price = next_open
                fill_price = reference_price * (1 - SLIPPAGE_RATE)

                gross = quantity * fill_price
                fee = commission_for(gross)
                slippage_cost = quantity * (
                    reference_price - fill_price
                )

                cash += gross - fee
                shares -= quantity

                trade_rows.append(
                    {
                        "date": execution_date,
                        "side": "SELL",
                        "quantity": quantity,
                        "reference_price": reference_price,
                        "fill_price": fill_price,
                        "gross": gross,
                        "fee": fee,
                        "slippage_cost": slippage_cost,
                        "total_cost": fee + slippage_cost,
                        "target_weight": float(row["target_weight"]),
                        "signal_date": current_date,
                    }
                )

    ledger = pd.DataFrame(ledger_rows).set_index("date")
    trades = pd.DataFrame(trade_rows)

    return ledger, trades


# ============================================================
# 六、买入并持有基准（同日起点）
# ============================================================

def run_buy_and_hold(
    bars: pd.DataFrame,
    initial_cash: float = INITIAL_CASH,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    基准策略：
      在共同回测起点的首个交易日开盘买入；
      之后一直持有至样本结束。
    """
    if bars.empty:
        raise ValueError("买入并持有基准没有可用数据。")

    cash = float(initial_cash)
    first_date = bars.index[0]
    first_open = float(bars["open"].iloc[0])

    fill_price = first_open * (1 + SLIPPAGE_RATE)

    quantity = floor_to_lot(
        cash / (fill_price * (1 + COMMISSION_RATE))
    )

    while quantity > 0:
        gross = quantity * fill_price
        fee = commission_for(gross)
        if gross + fee <= cash:
            break
        quantity -= LOT_SIZE

    gross = quantity * fill_price
    fee = commission_for(gross)
    slippage_cost = quantity * (fill_price - first_open)

    cash -= gross + fee

    equity = cash + quantity * bars["close"]
    ledger = pd.DataFrame(
        {
            "cash": cash,
            "shares": quantity,
            "close": bars["close"].astype(float),
            "equity": equity,
        },
        index=bars.index,
    )
    ledger.index.name = "date"

    trades = pd.DataFrame(
        [
            {
                "date": first_date,
                "side": "BUY",
                "quantity": quantity,
                "reference_price": first_open,
                "fill_price": fill_price,
                "gross": gross,
                "fee": fee,
                "slippage_cost": slippage_cost,
                "total_cost": fee + slippage_cost,
                "target_weight": 1.0,
                "signal_date": pd.NaT,
            }
        ]
    )

    return ledger, trades


# ============================================================
# 七、绩效指标
# ============================================================

def calculate_metrics(
    ledger: pd.DataFrame,
    trades: pd.DataFrame,
) -> dict:
    equity = ledger["equity"].astype(float).dropna()

    if len(equity) < 2:
        return {}

    daily_returns = equity.pct_change().dropna()

    elapsed_days = (
        equity.index[-1] - equity.index[0]
    ).days
    years = elapsed_days / 365.25

    total_return = equity.iloc[-1] / equity.iloc[0] - 1

    if years > 0 and equity.iloc[0] > 0:
        cagr = (
            equity.iloc[-1] / equity.iloc[0]
        ) ** (1 / years) - 1
    else:
        cagr = np.nan

    running_peak = equity.cummax()
    drawdown = equity / running_peak - 1
    max_drawdown = drawdown.min()

    daily_std = daily_returns.std(ddof=1)
    annualized_volatility = (
        daily_std * np.sqrt(TRADING_DAYS_PER_YEAR)
        if pd.notna(daily_std)
        else np.nan
    )

    if pd.notna(daily_std) and daily_std > 0:
        sharpe = (
            daily_returns.mean()
            / daily_std
            * np.sqrt(TRADING_DAYS_PER_YEAR)
        )
    else:
        sharpe = np.nan

    calmar = (
        cagr / abs(max_drawdown)
        if pd.notna(max_drawdown) and max_drawdown < 0
        else np.nan
    )

    exposure = (
        ledger["shares"].astype(float)
        * ledger["close"].astype(float)
        / equity
    ).replace([np.inf, -np.inf], np.nan).fillna(0.0)

    total_cost = (
        float(trades["total_cost"].sum())
        if not trades.empty
        else 0.0
    )

    return {
        "start": str(equity.index[0].date()),
        "end": str(equity.index[-1].date()),
        "initial_equity": float(equity.iloc[0]),
        "final_equity": float(equity.iloc[-1]),
        "total_return": float(total_return),
        "cagr": float(cagr),
        "annualized_volatility": float(annualized_volatility),
        "max_drawdown": float(max_drawdown),
        "sharpe_rf0": float(sharpe),
        "calmar": float(calmar),
        "trade_count": int(len(trades)),
        "total_cost": total_cost,
        "average_exposure": float(exposure.mean()),
    }


# ============================================================
# 八、主程序：共同起点、统一比较、输出文件
# ============================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="GoldTrend V5.2 核心持仓60% + 波段交易研究回测"
    )
    parser.add_argument(
        "--csv",
        required=True,
        help="518880黄金ETF日线CSV路径",
    )
    parser.add_argument(
        "--out",
        default="output",
        help="结果输出目录",
    )
    parser.add_argument(
        "--initial-cash",
        type=float,
        default=INITIAL_CASH,
        help="初始资金，默认100000元",
    )
    args = parser.parse_args()

    if args.initial_cash <= 0:
        raise ValueError("初始资金必须大于0。")

    # 1. 读取行情、计算指标和目标仓位。
    raw = load_bars(args.csv)
    features = calculate_indicators(raw)
    target = build_regime_and_targets(features)

    # 2. 找到所有指标首次完整可用的日期。
    valid = target[
        ["ma50", "ma200", "ema20", "atr14"]
    ].notna().all(axis=1)

    if not valid.any():
        raise ValueError(
            "数据长度不足，无法完成MA200、EMA20和ATR14指标预热。"
        )

    first_valid_date = valid[valid].index[0]

    # V5.2在first_valid_date收盘生成第一条有效信号，
    # 下一交易日开盘执行。因此双方绩效都从该下一交易日开始统计。
    first_valid_pos = raw.index.get_loc(first_valid_date)
    if first_valid_pos + 1 >= len(raw):
        raise ValueError("有效指标日期之后没有下一交易日，无法回测。")

    evaluation_start = raw.index[first_valid_pos + 1]

    # 3. V5.2保留first_valid_date作为信号日，
    # 账本随后从evaluation_start开始，确保与基准同日起点。
    target_for_run = target.loc[first_valid_date:]
    v52_ledger_all, v52_trades_all = run_backtest(
        target_for_run,
        args.initial_cash,
    )

    v52_ledger = v52_ledger_all.loc[
        v52_ledger_all.index >= evaluation_start
    ].copy()

    v52_trades = v52_trades_all[
        v52_trades_all["date"] >= evaluation_start
    ].copy() if not v52_trades_all.empty else v52_trades_all.copy()

    # 4. 买入持有基准同一天开盘买入。
    common_bars = raw.loc[evaluation_start:].copy()
    hold_ledger, hold_trades = run_buy_and_hold(
        common_bars,
        args.initial_cash,
    )

    # 5. 计算绩效。
    v52_metrics = calculate_metrics(v52_ledger, v52_trades)
    hold_metrics = calculate_metrics(hold_ledger, hold_trades)

    # 6. 输出结果。
    output_dir = Path(args.out)
    output_dir.mkdir(parents=True, exist_ok=True)

    target.to_csv(
        output_dir / "signals_and_targets.csv",
        encoding="utf-8-sig",
    )
    v52_ledger.to_csv(
        output_dir / "equity_curve.csv",
        encoding="utf-8-sig",
    )
    v52_trades.to_csv(
        output_dir / "trades.csv",
        index=False,
        encoding="utf-8-sig",
    )
    hold_ledger.to_csv(
        output_dir / "buy_hold_equity.csv",
        encoding="utf-8-sig",
    )
    hold_trades.to_csv(
        output_dir / "buy_hold_trades.csv",
        index=False,
        encoding="utf-8-sig",
    )

    summary = {
        "strategy": "V5.2_Core60_Swing40_RegimeB_ATR",
        "data": {
            "rows": int(len(raw)),
            "data_start": str(raw.index[0].date()),
            "data_end": str(raw.index[-1].date()),
            "first_indicator_valid_date": str(first_valid_date.date()),
            "common_evaluation_start": str(evaluation_start.date()),
            "common_evaluation_end": str(raw.index[-1].date()),
        },
        "parameters": {
            "initial_cash": args.initial_cash,
            "core_bull_weight": CORE_BULL_WEIGHT,
            "core_caution_weight": CORE_CAUTION_WEIGHT,
            "core_bear_weight": CORE_BEAR_WEIGHT,
            "max_swing_weight": MAX_SWING_WEIGHT,
            "ma_fast_period": MA_FAST_PERIOD,
            "ma_slow_period": MA_SLOW_PERIOD,
            "regime_confirm_days": REGIME_CONFIRM_DAYS,
            "ema_period": EMA_PERIOD,
            "atr_period": ATR_PERIOD,
            "atr_ladder": {
                "z_le_-2": 0.40,
                "-2_lt_z_le_-1": 0.30,
                "-1_lt_z_le_0": 0.20,
                "0_lt_z_le_1": 0.10,
                "z_gt_1": 0.00,
            },
            "lot_size": LOT_SIZE,
            "commission_rate": COMMISSION_RATE,
            "minimum_commission": MIN_COMMISSION,
            "slippage_rate": SLIPPAGE_RATE,
            "rebalance_band": REBALANCE_BAND,
            "execution": "t日收盘生成信号，t+1日开盘执行",
        },
        "v52": v52_metrics,
        "buy_and_hold": hold_metrics,
        "notes": [
            "研究回测，不是实盘交易建议，不连接券商。",
            "V5.2与买入持有基准从同一个交易日开始统计。",
            "最后一个交易日信号没有下一交易日开盘价，因此不执行。",
            "现金收益按0计算，未模拟涨跌停、停牌、盘口深度及税费差异。",
            "策略参数是待验证的实验设定，不代表历史最优参数。",
        ],
    }

    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n===== 回测区间 =====")
    print(f"数据起止：{raw.index[0].date()} 至 {raw.index[-1].date()}")
    print(f"指标首次有效：{first_valid_date.date()}")
    print(f"双方共同评价起点：{evaluation_start.date()}")

    print("\n===== V5.2 核心60% + 波段40% =====")
    print(json.dumps(v52_metrics, ensure_ascii=False, indent=2))

    print("\n===== 买入并持有基准（相同起点） =====")
    print(json.dumps(hold_metrics, ensure_ascii=False, indent=2))

    print(f"\n结果目录：{output_dir.resolve()}")


if __name__ == "__main__":
    main()
