# GoldTrend 量化研究

GoldTrend 用于 ETF 策略研究、时序验证与模拟交易。仓库包含 V5.2 黄金基线、V5.3 研究执行器、加权前三模拟盘、Excel 日报及 V5.4–V5.5 离线实验。

## 当前策略与研究结论

**2026-12-13 更新，行情截至 2026-12-11。** 后续研究以 V5.8 五资产组合为比较基准。V7.0 的两项黄金规则分别观察，均未接入模拟盘。现阶段冻结参数，优先积累新的前向样本。

黄金反弹方案 B 的历史往返从 11 笔扩至 18 笔。新增 7 笔合计亏损 2.43 元，全期相对基准多赚 674.32 元。年化对数收益差的 95% 区间仍包含零，尚不能确认稳定增益。

[策略总结与版本决策](STRATEGY.md) · [样本审计图](docs/v70/evidence.png) · [分情景回测汇总](docs/v70/independent.csv)

V5.6 至 V7.0 在此记录研究结论。对应的完整研究代码、行情和账户账本单独归档，以下命令仍用于仓库已有版本。

## 仓库目录

| 目录 | 内容 |
| --- | --- |
| [scripts](scripts/) | 实验、模拟盘和报表入口 |
| [策略与模拟盘模块](GoldTrend_V5.3/modules/) | 策略、成交、行情、研究、知识库索引和策略排名 |
| [实验登记](GoldTrend_V5.3/experiments/) | 策略参数、样本窗口和校验口径 |
| [前向运行说明](GoldTrend_V5.3/forward/) | 独立模拟盘与日报运行方式 |
| [参考代码](references/) | V5.2 冻结基线与 CoreSwing 历史版本 |

## 连续回测与策略评分

[离线复跑说明](README_SCORE.md) 覆盖 V5.4 的 106 套策略、四种成交情景和 V2.0 滚动评分。研究结果独立输出，原 93 套排名和模拟盘保持冻结。

[V5.5 同步下跌保护实验](README_TIMING.md) 在相同的动态风险预算基准上比较周更、日更以及每日可减仓每周恢复三种规则。

## 本地运行

在仓库根目录使用 Python 3.13。

```powershell
python -m pip install -r requirements.txt
python -B scripts/goldtrend.py list
python -B scripts/goldtrend_ranked.py --help
```

首次复跑从本机整合版或已有归档恢复冻结输入。黄金日线放在 `references/v52/518880_daily.csv`，跨资产数据与企业行为快照恢复到 `GoldTrend_V5.3/knowledge/20261208-cross-asset/` 的 `data/` 与 `quality/`。复跑部分实验还需要恢复相应的上游实验结果。可通过 `--research` 和 `--archive` 指定其他数据目录。按原始字节复制冻结文件，再运行 `python -B scripts/goldtrend.py doctor` 核验。

仓库包含代码、运行说明、实验参数、历史排名和轻量研究记录。原始行情、第三方资料、运行账本、Excel 报表和本地凭据在自己的运行目录管理。日报依赖与结算流程见[加权前三运行说明](GoldTrend_V5.3/forward/ranked_paper_20261209/RUNBOOK.md)。

[整合说明](INTEGRATION.md) · [研究检查点](GoldTrend_V5.3/PROJECT_CHECKPOINT.md)
