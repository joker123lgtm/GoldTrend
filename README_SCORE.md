# GoldTrend 综合评分 V2.0 · 研究复算包

本仓库在公开基线 `a7ddd2d` 上加入 V5.4 连续回测和 V2.0 评分，保留原来的模拟账户入口。下面的离线研究不改动模拟盘、历史排名或运行账本。

在仓库根目录使用 Python 3.13。将冻结行情放在与仓库同级的 `data` 目录。需要 159934、510300、513100、518880 的四份 `<代码>_daily_unadjusted.csv`，包含 date、open、high、low、close、volume，按交易日升序排列。请为每次运行选择尚不存在的输出目录。

```shell
python -m pip install -r requirements.txt
python -B scripts/replay_score.py --data ../data --out outputs/score-v2
python -B scripts/check_results.py outputs/score-v2
```

也可通过统一入口运行 `python -B scripts/goldtrend_ranked.py score-v2 --data ../data --out outputs/score-v2`。复算不需要联网拉取行情。评分参数见 GoldTrend_V5.3/experiments/score_v2.json，校准值见 v54_continuous_fit.json，回测在校准参数与冻结值不一致时停止。

2018 年以前的数据用于预热和校准。原始腾讯日线截至 2023 年底，新浪日线从 2024 年接续，成交量按手计。两家源每只基金有 310 个重叠交易日，开高低收一致。159934 有 4 天新浪成交量为零，重叠区间使用腾讯。513100 于 2022-01-13 停牌拆分，159934 于 2025-09-22 合并份额。510300 分红按登记日、除息日和到账日处理，分红记录来自 https://fundf10.eastmoney.com/fhsp_510300.html 。

每套初始资金 100,000 元，2018-01-02 至 2026-12-11 各有 2,170 个交易日。四个成交情景分别为基础、抬高成本、延迟一天、联合压力。用 252 个交易日折算年化，夏普按无风险利率零计算。年末继续持仓，交易费和滑点随交易计入，开盘价作为成交代理。回测无法重现竞价队列及全部成交障碍。

summary.csv 为总排名，annual.csv 为年度结果，returns_*.csv 为四种情景净日收益，details.csv 为 424 条完整路径的汇总，rolling.csv 为 152,958 条三年滚动分数和指标，correlation.csv 为基础净日收益相关矩阵。收益率和回撤以小数保存，0.01 表示 1%。2026 年数据止于 12 月 11 日，未参与最差完整年度筛查。历史回测经过策略筛选，重叠窗口不独立，不应将结果解读成未来盈利概率。
