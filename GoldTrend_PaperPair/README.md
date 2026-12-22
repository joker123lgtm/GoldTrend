# GoldTrend 双模拟盘 · V5.8 与 V6.4 B

2026-12-22 发布源码。两个账户各以 100,000 元虚拟资金、零持仓起步。程序只做模拟记账，没有券商接口。已在运行的模拟盘无需重新安装。

## 先离线验证

使用 Python 3.10 或更高版本，仅依赖标准库。下列命令均从仓库根目录执行。

```powershell
python -B -X utf8 GoldTrend_PaperPair/app/selfcheck.py
```

自检使用临时账本、固定预热数据和模拟行情，检查首次建账、重复执行、缺日回滚、补跑、涨停、分红、短融阈值与对照库只读。通过时显示 `Self-test OK`。自检无需网络，也不注册任务。

## 两个版本有什么区别

| 版本 | 代码 | 规则 |
| --- | --- | --- |
| A 组 V5.8 meal10Fed | [model.py](app/model.py) | `targets` 计算黄金趋势投票、纳指动量、波动率及加息和月末走弱条件。`planned` 优先安排主仓，再分配红利、豆粕和国债。`settle` 处理成交、费用和分红。 |
| B 组 V6.4 B | [cash_rule.py](app/cash_rule.py) · [supplement.json](app/supplement.json) | 先为共同计划预留资金。满足月初入场和 15% 现金缓冲等条件时，最多持有一手短融 ETF 511360。现金低于 5% 时申请退出，受阻则重试。 |

两个版本共用 [数据获取](app/feeds.py)、[每日结算](app/runner.py)和[对比报表](app/report.py)。信号使用已完成交易日的数据，次日开盘价代理成交。单边佣金万分之 1.5，最低 5 元，另计万分之 2 滑点。日线无法证明开盘时可以成交，停牌、排队和冲击成本需另外核验。

## 启动新的模拟盘

**手动运行与 Windows 定时运行使用不同的账本。** 选择其中一种即可。首次更新需要联网，成功后以最近已完成的交易日为起点。当天行情从北京时间 15:30 起纳入。交易日 09:15 至 15:30 之间首次启动会跳过当日开盘。

### 手动运行

```powershell
python -B -X utf8 GoldTrend_PaperPair/app/runner.py update
python -B -X utf8 GoldTrend_PaperPair/app/runner.py status
```

`update` 拉取行情并结算，按交易日去重。账本和输出保存在仓库内的 `GoldTrend_PaperPair/data/`。`status` 需要先建账，会重写本地报表、下一交易日计划和日志。仅查看已有结果时直接打开 `data/comparison.html`。

### Windows 定时运行（可选）

在 Windows 10/11 上运行 `01-Install.cmd` 会校验 [files.json](files.json)、复制程序到 `%LOCALAPPDATA%\GoldTrend-PaperPair-Standalone`，运行离线自检，注册同名独立任务并立即触发首次联网更新。该安装版的所有输出都在独立安装目录中。已有不同文件或同名任务配置冲突时安装会停止。

任务每天北京时间 18:45 执行，失败后每隔 30 分钟重试，最多两次。需保持用户登录，唤醒和补跑取决于系统设置。安装后可用 `04-Check.cmd` 查看状态，`02-Report.cmd` 重建报表，`03-Update.cmd` 手动更新安装版。单纯下载源码不会创建任务。

## 数据和复现边界

- [seed.json](app/seed.json) 只包含截至 2026-12-11 的 340 个交易日预热行情、政策变动和截止日期。[2026.json](app/2026.json) 提供当年交易日。后续更新依赖在线行情、分红公告、美联储信息及跨年交易日历。单次待补超过 300 个交易日时程序会停止，需分段核查。
- 账本、原始响应、报表和计划保存在 `data/`，安装回执为 `installation.json`。这些内容仅限本地。可选的 V5.0 对照只读程序目录旁的 `GoldTrend/paper.sqlite`，缺失时对照列留空，双盘可独立运行。
- 历史预热不计收益。`BACKFILL`、`LATE_SETTLE` 和 `EX_REPLAY` 分别代表事后补算、延迟入账和除息重算。评估前向表现须单独核对计划时间和成交可行性。
- `app/` 保留部署版的计算与运行文件。安装目录和任务名仅在仓库版 [setup_pair.py](setup_pair.py) 中隔离。V7.0 冻结研究脚本沿用原工作区路径，完整回放另需本地研究库和历史快照。
