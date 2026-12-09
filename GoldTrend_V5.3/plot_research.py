"""Render research figures from the saved GoldTrend V5.3 experiment ledgers."""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.font_manager as fonts
from matplotlib.lines import Line2D
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter, MaxNLocator
import numpy as np
import pandas as pd

PAPER = "#F7F8FA"
TEXT = "#172B3C"
SECONDARY = "#536678"
GRID = "#DCE3EA"
FOLDS = ("2018-2019", "2020-2021", "2022-2023")
FOLD_LABELS = ("2018–2019", "2020–2021", "2022–2023")
SCENARIOS = ("base", "cost_stress", "delay_2", "combined_stress")
SCENARIO_LABELS = ("基础", "高成本", "延迟两日", "高成本＋延迟")
MODES = ("prior_close", "q95_reserve", "upper_limit_reserve")
BUDGET_LABELS = ("按昨收定量", "历史跳空预留", "涨幅上限预留")
A, C, G, H = "A_V5_0", "C_V50_voltarget_12", "G_vol12_weekly", "H_vol12_fast_cut"
MAIN = (A, C, G, H)
LABELS = {A: "A · V5.0 原版", C: "C · 12% 日更", G: "G · 12% 周更", H: "H · 12% 快降慢升"}
COLORS = {A: "#50647B", C: "#166FC1", G: "#138475", H: "#BA6913"}
LINESTYLES = {A: (0, (4, 2)), C: "-", G: (0, (1, 1)), H: (0, (5, 2, 1, 2))}


def set_style():
    font_dir = Path("C:/Windows/Fonts")
    candidates = [font_dir / "msyh.ttc", font_dir / "msyhbd.ttc"]
    for path in candidates:
        if path.is_file():
            fonts.fontManager.addfont(path)
    available = {font.name for font in fonts.fontManager.ttflist}
    family = [name for name in ("Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC", "DejaVu Sans")
              if name in available]
    plt.rcParams.update({
        "font.family": family,
        "font.size": 11, "axes.labelcolor": SECONDARY, "axes.titlecolor": TEXT,
        "text.color": TEXT, "xtick.color": SECONDARY, "ytick.color": SECONDARY,
        "axes.facecolor": "white", "figure.facecolor": PAPER,
        "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
        "axes.edgecolor": GRID, "grid.color": GRID, "grid.linewidth": 0.75,
        "axes.unicode_minus": True, "savefig.facecolor": PAPER,
    })


def heading(fig, title, subtitle, footnote):
    fig.text(.065, .968, title, fontsize=23, fontweight="bold", va="top")
    fig.text(.065, .917, subtitle, fontsize=11, color=SECONDARY, va="top")
    fig.text(.065, .023, footnote, fontsize=9.5, color=SECONDARY, va="bottom")


def legend(fig):
    handles = [Line2D([0], [0], label=LABELS[k], color=COLORS[k],
                      linestyle=LINESTYLES[k], linewidth=2.5) for k in MAIN]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(.06, .886),
               ncols=4, frameon=False, columnspacing=1.65, handlelength=2)


def axis_style(ax, pct=False):
    ax.set_axisbelow(True)
    ax.grid(axis="y")
    ax.tick_params(length=0, pad=5)
    ax.yaxis.set_major_locator(MaxNLocator(5))
    if pct:
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))


def finish(fig, folder, filename):
    fig.savefig(folder / filename, dpi=172)
    plt.close(fig)


def grouped(ax, rows, keys, labels, metric, title, unit="", reverse=False):
    centers = np.arange(len(keys), dtype=float)
    width = .18
    samples = []
    for i, strategy in enumerate(MAIN):
        vals = rows.loc[strategy, metric].reindex(keys).to_numpy()
        if reverse:
            vals = -vals
        samples.extend(vals)
        ax.bar(centers + (i - 1.5) * width, vals, width=.155, color=COLORS[strategy])
    ax.set_title(title, loc="left", fontweight="bold", pad=11)
    ax.set_xticks(centers, labels)
    if unit == "%":
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    elif unit:
        ax.set_ylabel(unit)
    ax.set_ylim(0 if min(samples) >= 0 else min(samples) * 1.15, max(samples) * 1.13)
    axis_style(ax)


def performance(metrics, folder):
    data = metrics.loc[metrics.scenario.eq("base") & metrics["mode"].eq("q95_reserve")]
    indexed = data.set_index(["strategy", "fold"])
    panels = [
        ("cagr", "净年化收益", "%", False), ("sharpe_rf0", "净夏普比率", "", False),
        ("max_drawdown", "最大回撤幅度（越低越好）", "%", True),
        ("average_exposure", "日均实际仓位", "%", False),
        ("annual_turnover", "年化换手", "%", False), ("total_cost", "佣金与滑点合计", "元", False),
    ]
    fig, axes = plt.subplots(2, 3, figsize=(12.8, 7.6))
    heading(fig, "GoldTrend V5.3  策略表现",
            "518880 华安黄金 ETF  |  三段历史验证  |  基础成本、盘前定量与历史跳空预留",
            "每段从 10 万元现金独立起算。回撤以损失幅度表示。横向比较使用相同执行规则。")
    legend(fig)
    fig.subplots_adjust(left=.067, right=.98, top=.79, bottom=.105, wspace=.27, hspace=.48)
    for ax, (metric, title, unit, reverse) in zip(axes.flat, panels):
        grouped(ax, indexed, FOLDS, FOLD_LABELS, metric, title, unit, reverse)
    finish(fig, folder, "01-strategy-metrics.png")


def equity_charts(ledger, folder):
    ledger = ledger.loc[ledger.scenario.eq("base") & ledger["mode"].eq("q95_reserve")]
    fig, axes = plt.subplots(2, 3, figsize=(12.8, 7.6), sharey="row")
    heading(fig, "净值与回撤路径",
            "518880  |  基础成本与历史跳空预留  |  每个区间独立起算",
            "净值以 10 万元初始资金归一化为 100。回撤相对本区间迄今最高净值计算，包含初始净值。")
    legend(fig)
    fig.subplots_adjust(left=.07, right=.98, top=.79, bottom=.11, wspace=.115, hspace=.20)
    for idx, (fold, label) in enumerate(zip(FOLDS, FOLD_LABELS)):
        group = ledger.loc[ledger.fold.eq(fold)]
        for key in MAIN:
            rows = group.loc[group.strategy.eq(key)].sort_values("date")
            dates = rows.date.to_numpy()
            nav = rows.equity.to_numpy() / 1000
            peak = np.maximum.accumulate(np.r_[100, nav])[1:]
            style = {"color": COLORS[key], "linestyle": LINESTYLES[key], "linewidth": 1.5}
            axes[0, idx].plot(dates, nav, **style)
            axes[1, idx].plot(dates, nav / peak - 1, **style)
        axes[0, idx].set_title(label, loc="left", fontweight="bold", pad=10)
        for row, ax in enumerate(axes[:, idx]):
            axis_style(ax, pct=row == 1)
            ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 7]))
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%y/%m"))
            ax.set_xlim(group.date.min(), group.date.max())
            ax.axhline(100 if row == 0 else 0, color=GRID, linewidth=1.05, zorder=0)
    axes[0, 0].set_ylabel("净值")
    axes[1, 0].set_ylabel("回撤")
    finish(fig, folder, "02-equity-drawdown.png")


def execution(metrics, folder):
    stress = metrics.loc[metrics.fold.eq("2022-2023") & metrics["mode"].eq("q95_reserve")]
    indexed = stress.set_index(["strategy", "scenario"])
    fig, axes = plt.subplots(2, 3, figsize=(12.8, 7.8))
    heading(fig, "压力测试与执行差异",
            "上排为 2022–2023 历史验证的四种执行场景。下排汇总三段历史回放。",
            "下排汇总跨 4 策略 × 3 区间 × 4 场景。同一交易日可重复出现。成交为开盘价代理模拟。")
    legend(fig)
    fig.subplots_adjust(left=.07, right=.98, top=.79, bottom=.102, wspace=.285, hspace=.50)
    for ax, metric, title, unit in zip(axes[0], ("cagr", "sharpe_rf0", "max_drawdown"),
                                       ("净年化收益", "净夏普比率", "最大回撤幅度（越低越好）"),
                                       ("%", "", "%")):
        grouped(ax, indexed, SCENARIOS, SCENARIO_LABELS, metric, title, unit, metric == "max_drawdown")
        ax.tick_params(axis="x", labelsize=9)
    totals = metrics.groupby("mode").sum(numeric_only=True).reindex(MODES)
    baseline = metrics.loc[metrics["mode"].eq("prior_close")].set_index(["fold", "scenario", "strategy"])
    exposure = [100 * (metrics.loc[metrics["mode"].eq(mode)].set_index(
        ["fold", "scenario", "strategy"]
    ).average_exposure - baseline.average_exposure).mean() for mode in MODES]
    series = [
        ("现金不足未成交", totals.cash_gap_no_fill.to_numpy(), "次"),
        ("预定买单缩量", totals.reduced_order_sizes.to_numpy(), "笔"),
        ("相对昨收定量的平均仓位差", exposure, "百分点"),
    ]
    for ax, (title, values, ylabel) in zip(axes[1], series):
        bars = ax.bar(np.arange(3), values, color=["#617386", "#2978AB", "#8D6DA9"], width=.54)
        axis_style(ax)
        ax.set_title(title, loc="left", fontweight="bold", pad=11)
        ax.set_xticks(np.arange(3), BUDGET_LABELS, fontsize=9)
        ax.set_ylabel(ylabel)
        if ylabel == "百分点":
            ax.bar_label(bars, labels=[f"{v:.2f}" for v in values], padding=4, fontsize=9)
            ax.set_ylim(min(values) * 1.27, .075)
        else:
            ax.bar_label(bars, labels=[f"{v:.0f}" for v in values], padding=4, fontsize=9)
            ax.set_ylim(0, max(values) * 1.22)
    finish(fig, folder, "03-execution-and-stress.png")


def uncertainty(intervals, folder):
    fig, axes = plt.subplots(1, 3, figsize=(12.8, 7.0), sharey=True)
    heading(fig, "稳健性检验：候选策略相对 V5.0",
            "点为原始差值，横线为条件 95% 区间。所有场景的区间都跨过零线。",
            "同日配对，20 个交易日为一块，重复抽样 4,000 次。已查看历史，区间未校正候选筛选。")
    fig.subplots_adjust(left=.17, right=.98, top=.79, bottom=.116, wspace=.18)
    groups = [(scenario, k) for scenario in SCENARIOS for k in (C, G, H)]
    positions = [14.0 - i - (i // 3) * .65 for i in range(len(groups))]
    labels = [f"{SCENARIO_LABELS[i // 3]}  {k.split('_')[0]}" for i, (_, k) in enumerate(groups)]
    attrs = [
        ("annualized_growth", "净年化增长率差", "百分点", 100),
        ("sharpe", "净夏普差", "", 1),
        ("worst_fold_drawdown", "最深回撤改善", "百分点（正值为变浅）", 100),
    ]
    for ax, (stat, title, unit, factor) in zip(axes, attrs):
        data = intervals.loc[intervals.statistic.eq(stat)].set_index(["scenario", "strategy"])
        ax.axvline(0, color="#818B96", linewidth=1.25, linestyle=(0, (4, 3)))
        for i, ((scenario, strategy), y) in enumerate(zip(groups, positions)):
            row = data.loc[(scenario, strategy)]
            ax.hlines(y, row.conditional_p025 * factor, row.conditional_p975 * factor,
                      color=COLORS[strategy], linewidth=1.85)
            ax.scatter(row.observed_delta * factor, y, s=25, color=COLORS[strategy],
                       marker={"C": "o", "G": "s", "H": "D"}[strategy[0]], zorder=3)
            if i in (2, 5, 8):
                ax.axhline((y + positions[i + 1]) / 2, color=GRID, linewidth=.7, zorder=0)
        ax.tick_params(length=0)
        ax.set_yticks(positions, labels)
        ax.set_ylim(positions[-1] - .7, positions[0] + .8)
        ax.xaxis.set_major_locator(MaxNLocator(5))
        ax.set_title(title, loc="left", fontweight="bold", pad=11)
        if unit:
            ax.set_xlabel(unit)
    fig.legend(handles=[Line2D([0], [0], marker=shape, color=COLORS[k], label=LABELS[k], linewidth=0)
                        for k, shape in zip((C, G, H), ("o", "s", "D"))],
               loc="upper left", bbox_to_anchor=(.06, .882), ncols=3, frameon=False)
    finish(fig, folder, "04-paired-uncertainty.png")


def equal_exposure_chart(metrics, output):
    rows = metrics.loc[metrics.period.eq("validation") & metrics.scenario.eq("base")].set_index("strategy")
    order = ("A_V5_0", "B_V5_0_fixed_scale", "C_V50_voltarget_12", "D_V50_voltarget_15",
             "E_votes_fixed_scale", "F_vol12_smooth5")
    labels = ("A 原版", "B 固定缩放", "C 12% 日更", "D 15% 日更", "E 纯投票", "F 平滑")
    colors = (COLORS[A], "#778594", COLORS[C], "#7564A3", "#7D7165", "#1F858B")
    fig, axes = plt.subplots(2, 3, figsize=(12.8, 7.4))
    heading(fig, "早期等仓位实验：A–F 组",
            "2022–2023 历史验证  |  基础成本  |  此实验使用开盘价代理定量",
            "B 的 0.98 与 E 的 0.90 均在训练期冻结。此处执行模型与其他图不同，请分开比较。")
    fig.subplots_adjust(left=.065, right=.98, top=.82, bottom=.11, wspace=.24, hspace=.49)
    panels = [
        ("cagr", "净年化收益", "%"), ("sharpe_rf0", "净夏普比率", ""),
        ("max_drawdown", "最大回撤幅度", "%"), ("average_exposure", "日均实际仓位", "%"),
        ("annual_turnover", "年化换手", "%"), ("trade_count", "成交笔数", "笔"),
    ]
    for ax, (key, title, unit) in zip(axes.flat, panels):
        values = rows.loc[list(order), key].abs().to_numpy()
        ax.bar(range(6), values, width=.65, color=colors)
        axis_style(ax, pct=unit == "%")
        ax.set_xticks(range(6), labels, fontsize=8.5, rotation=15, ha="right")
        ax.set_ylim(0, max(values) * 1.14)
        ax.set_title(title, loc="left", fontweight="bold", pad=11)
        if unit == "笔":
            ax.set_ylabel(unit)
        for i, value in enumerate(values):
            label = f"{value:.1%}" if unit == "%" else f"{value:.2f}" if not unit else f"{value:.0f}"
            ax.text(i, value + max(values) * .022, label, ha="center", va="bottom", fontsize=8)
    finish(fig, output, "05-equal-exposure.png")


def render(project, output):
    set_style()
    root = project / "runs"
    latest = root / "buy_budget_walkforward_20261208"
    metrics = pd.read_csv(latest / "metrics.csv")
    daily = pd.read_csv(latest / "daily_ledger.csv", parse_dates=["date"])
    intervals = pd.read_csv(root / "robustness_audit_20261208/paired_intervals.csv")
    legacy = pd.read_csv(root / "equal_exposure_20261208/metrics.csv")
    if len(metrics) != 144 or len(intervals) != 36:
        raise ValueError("Unexpected run size")
    if not (intervals.conditional_p025.le(0) & intervals.conditional_p975.ge(0)).all():
        raise ValueError("Review the plot's quantitative summary against the updated intervals")
    output.mkdir(parents=True, exist_ok=False)
    performance(metrics, output)
    equity_charts(daily, output)
    execution(metrics, output)
    uncertainty(intervals, output)
    equal_exposure_chart(legacy, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    render(args.project, args.out)
