# GoldTrend 整合版

整合版统一了 V5.2 可复现基线、CoreSwing 历史源代码、V5.3 研究执行器及加权前三策略。默认读取随包提供的 V5.2 引用快照，正常复跑无需指向原运行目录。产品公告和历史信号参数沿用已核验快照。

## 参考代码如何归档

| 来源 | 整合后的处理 |
| --- | --- |
| `GoldTrend_V5.2_Research` | `references/v52/` 保存固定的基线代码、518880 日线、指标表和研究说明。A/C 协议按原 SHA-256 核对。 |
| `GoldTrend_V5.2_CoreSwing_v1` 和 `GoldTrend_V5.2_Research` | 两份字节相同的 CoreSwing 第一版合为一份。规则有变化的第二版和三种再入场方式另有独立源文件。统一对比入口保留原始信号。 |
| `gold_research.py` 和 `GoldTrend/backtest_v5.py` | 保存于 `references/legacy/`，供对旧研究复查。 |
| `GoldTrend` 和 `GoldTrend_V5_paper` | 现役和旧复制版各有原目录。整合版的 V5.0 对照采用已通过冻结构校验的 V5.2 A 规则。实际模拟账户、调度、临时账户、数据库和本机配置由原位置持有。 |
| 工作区 V5.3 | 按策略、模拟盘、策略研究、知识库、策略数据表和数据的六个入口维护。历史脚本按原路径相对布局保留。 |

## 运行和比较

从整合版目录运行，复跑输出使用新路径。

```powershell
python -B scripts/goldtrend.py doctor
python -B scripts/goldtrend.py list
python -B scripts/goldtrend.py compare-legacy --out GoldTrend_V5.3/runs/legacy_comparison_local
python -B scripts/goldtrend.py replay risk-balance --out GoldTrend_V5.3/runs/risk_balance_replay_local
```

`compare-legacy` 比较 V5.0 A、三套加权黄金策略以及五套 CoreSwing/再入场规则。各策略使用同一份 518880 历史数据、同一套 V5.3 开盘代理成交和费率。V5.2 原脚本中自带的执行参数保存在源文件内，统一比较使用 V5.3 执行参数。统一比较用于判断信号差异，不改写原结果。回测截止 2023-12-29，按三段时序窗口和四种成本/延迟场景报告。

2022–2023 基础场景中，V5.0 A 净年化 11.08%、夏普 1.166、最大回撤 −8.59%。CoreSwing 再入场 C 是旧 CoreSwing 组中净年化最高的一项，为 6.01%、0.906、−7.67%。近期加权第一的 15/60 周更波控为 15.31%、1.518、−6.05%。本轮没有从旧代码提取出可以替换当前前三模拟策略的证据。[统一对比指标](GoldTrend_V5.3/runs/legacy_comparison_20261209/metrics.csv)

加权前三的每日模拟盘与 Excel 报表由整合版维护。原账户文件留在工作区供查阅。V5.0 及其他研究模拟盘各自在原路径运行。历史回放账本可按各实验入口另行生成。[模拟盘与日报运行说明](GoldTrend_V5.3/forward/ranked_paper_20261209/RUNBOOK.md)
