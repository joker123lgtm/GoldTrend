# 加权前三独立模拟盘

三套 518880 黄金策略各持一套虚拟资金，期初均为 100,000 元。资金和盈亏独立记录，用于同一 ETF 上的策略比较。排名、配置和来源指纹见 [策略数据表](../../modules/strategy_tables/README.md)。历史预检只使用 2026-12-08 已完成日线。首份有效委托使用 2026-12-09 或之后的收盘数据，在下一交易日可核验的开盘模拟成交。

每个交易日北京时间 15:35 运行。调度先核对上交所 518880 当日的开盘停复牌和自上一账本日期起的基金份额或分红变动。结果保存到本目录 `evidence/YYYY-MM-DD.json`。日线与 09:30 成交量通过公开源核验。证据不足时保持该开盘的一致未成交结果。发生新份额或现金事件时暂停并说明原因。历史补录只允许收盘估值。结算日账本不可重记。三套均采用相同前一收盘定量、佣金、滑点、整数手和 ADV 限制。

```powershell
python -B scripts/goldtrend_ranked.py status
python -B scripts/goldtrend_ranked.py tick --evidence GoldTrend_V5.3/forward/ranked_paper_20261209/evidence/YYYY-MM-DD.json
```

账户状态由 `genesis.json` 与 `sessions/YYYY-MM-DD.json` 组成。每日文件保留盘口证据、模拟成交、费用、现金、权益和下一交易日计划。该脚本只维护本地仿真账本。

## D 盘整合版日报

整合版的运行根目录为 `D:/AI/量化/GoldTrend_Integrated`。Codex 调度名为「GoldTrend 加权前三策略模拟盘」，编号为 `cb144886-a101-4aed-a606-1186676ddbf9`。`daily` 校验当日证据、结算并生成 `reports/GoldTrend_加权前三模拟盘.xlsx`。若结算成功但 Excel 被占用，关闭文件后可重跑 `report`，也可重复运行 `daily`。同一交易日只结算一次。`--node` 使用 Codex 桌面工作区依赖的 Node.js，`--style-tool` 使用 spreadsheets 技能的 `container_tools/set_default_font.py`。

```powershell
python -B scripts/goldtrend_ranked.py daily --evidence $evidencePath --node $nodePath --style-tool $styleToolPath
python -B scripts/goldtrend_ranked.py report --node $nodePath --style-tool $styleToolPath
```

日线和实盘开盘分钟数据来自腾讯公开行情，休市、停复牌以及分红和份额折算查上交所及基金管理人公告。日报显示最后结算日。首日收盘先生成计划，下一交易日按当时可核验的开盘状态判断是否模拟成交。错过的交易日只补估值，遇到公告或行情缺口时停止入账并保留上一次成功的报表。

报表保留 93 套历史排名前 3 的数值，同时用新账本计算前向指标。净年化与夏普至少需要 20 个日收益，夏普遇零波动时留空。三项齐全后将当前指标映射到固定的 93 个历史分布，按净年化 50%、最大回撤 30%、夏普 20% 加权。历史顺序冻结，用于维持同一组前向比较。
