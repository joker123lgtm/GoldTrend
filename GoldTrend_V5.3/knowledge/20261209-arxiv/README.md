# GoldTrend arXiv 研究索引 · 2026-12-09

本批新增 34 篇，与原 10 篇的 arXiv 编号去重。逐项核对官方标题、摘要和 arXiv 编号，按研究问题归档。标题链接进入 arXiv，原文下载及 SHA-256 见 [来源清单](source_manifest.csv)。本页右栏是 GoldTrend 的设计判断，结果以实际回测为准。其余论文作为摘要索引使用，重点阅读范围记在 [方法笔记](METHODS.md)。

## 趋势、信号速度与市场状态（6 篇）

| 论文 | 作者研究 | GoldTrend 对照或用途 |
| --- | --- | --- |
| [1404.3274 · Two centuries of trend following](https://arxiv.org/abs/1404.3274) | 跨四类资产及长历史的趋势现象。 | 以单一长趋势为基准，登记两个固定期限的消融试验。 |
| [2607.01550 · Is Trend Still Your Friend?](https://arxiv.org/abs/2607.01550) | 从刻度与市场微观结构解释部分短期趋势衰退。 | 报告各组换手与开盘摩擦，保留慢信号对照。 |
| [2501.07135 · Follow the Leader](https://arxiv.org/abs/2501.07135) | 将商品期货单资产趋势和网络动量结合。 | 资产数量少，先保留黄金与纳指各自的信号。 |
| [2106.08420 · Trend-Following Strategies via Dynamic Momentum Learning](https://arxiv.org/abs/2106.08420) | 以动态方法估计期货趋势信号。 | 用固定双周期作为低参数的研究起点。 |
| [2310.10500 · Few-Shot Learning Patterns in Financial Time-Series for Trend-Following Strategies](https://arxiv.org/abs/2310.10500) | 注意力模型在不同资产和状态间传递趋势形态。 | 样本与标的规模有限，保留为文献索引。 |
| [2105.13727 · Slow Momentum with Fast Reversion](https://arxiv.org/abs/2105.13727) | 趋势反转与变点检测。 | 用已完成的收盘信号验证反转期损失。 |

## 波动预测与下行风险（7 篇）

| 论文 | 作者研究 | GoldTrend 对照或用途 |
| --- | --- | --- |
| [2611.32638 · Semivariance and Semivolatility in Portfolio Selection](https://arxiv.org/abs/2611.32638) | 比较半方差、半波动率及相应组合目标。 | 只替换风险估计，保留原目标、持仓上限与动量门槛。 |
| [2503.00851 · Forecasting realized volatility in the stock market](https://arxiv.org/abs/2503.00851) | 将路径信息引入已实现波动率预测。 | 有高频数据后再对照简单估计；日线研究先保持 60 日窗。 |
| [1712.08057 · On Long Memory Origins and Forecast Horizons](https://arxiv.org/abs/1712.08057) | 研究长记忆来源假设对预测跨度的影响。 | 逐期验证不同观察尺度，避免把持续性归为单一机制。 |
| [2510.24443 · GNAR-HARX Models for Realised Volatility](https://arxiv.org/abs/2510.24443) | 将网络、不同周期和外生数据用于波动预测。 | 外生数据需要可见时间戳，当前实验不引入。 |
| [1209.5190 · The Reactive Volatility Model](https://arxiv.org/abs/1209.5190) | 描述价格下跌与波动上升的非对称反应。 | 对照下行估计是否在弱市更早缩仓。 |
| [0904.1107 · Scaling and memory in the return intervals of realized volatility](https://arxiv.org/abs/0904.1107) | 分析上证综指及成分股分钟波动事件的间隔。 | 压力期可能聚集，区间估计保留连续时间块。 |
| [2601.13014 · A machine learning approach to volatility forecasting](https://arxiv.org/abs/2601.13014) | 比较机器学习预测道指成分股已实现方差。 | 记录预测误差和净交易结果是两个目标，本轮先验证简单风险估计。 |

## 回撤、尾部与执行（8 篇）

| 论文 | 作者研究 | GoldTrend 对照或用途 |
| --- | --- | --- |
| [1710.04818 · A General Framework for Portfolio Theory, Part II](https://arxiv.org/abs/1710.04818) | 讨论组合理论中的凸回撤风险度量。 | 同报按折回撤和不重置的连续回撤。 |
| [2607.03082 · Portfolio Optimization and Tail-Risk Analytics of Actively Managed ETFs](https://arxiv.org/abs/2607.03082) | 对多只主动基金估计组合和尾部风险。 | 主动 ETF 样本和本项目 QDII 交易规则不同，仅借鉴压力结果拆解。 |
| [2608.20179 · Dynamic Portfolio Optimization under CVaR Constraints](https://arxiv.org/abs/2608.20179) | 研究连续时间终值损失的 CVaR 约束。 | 终值尾损与持有期最大回撤分别报告。 |
| [2610.09246 · Conditional value-at-risk under reward-penalty mechanism](https://arxiv.org/abs/2610.09246) | 在分布不确定下研究带奖惩的稳健 CVaR。 | 保留为尾部风险研究索引。 |
| [2412.11575 · Cost-aware Portfolios in a Large Universe of Assets](https://arxiv.org/abs/2412.11575) | 将交易成本纳入多资产再平衡目标。 | 用扣费后的年化做选择，并统计滑点和费用。 |
| [1203.4156 · Optimal Investment Under Transaction Costs](https://arxiv.org/abs/1203.4156) | 研究权重越界才调仓的投资方法。 | 沿用已有 5 个百分点的交易带，避免同时改信号与成本规则。 |
| [2201.11962 · Risk-Sensitive Optimal Execution](https://arxiv.org/abs/2201.11962) | 将 CVaR 用于有冲击和随机波动的清算。 | 保留延迟和高滑点作为压力代理。 |
| [2308.02820 · Reinforcement Learning for Financial Index Tracking](https://arxiv.org/abs/2308.02820) | 动态指数跟踪及跟踪误差目标。 | 当目标为收益和回撤时，先沿用可解释的直接持有基准。 |

## 风险预算、估计与黄金分散（9 篇）

| 论文 | 作者研究 | GoldTrend 对照或用途 |
| --- | --- | --- |
| [1403.1889 · Introduction to Risk Parity and Budgeting](https://arxiv.org/abs/1403.1889) | 区分投入资金与风险贡献，并介绍风险预算。 | 同报资金配比和实际平均仓位。 |
| [2202.10721 · Risk Parity Portfolios with Skewness Risk](https://arxiv.org/abs/2202.10721) | 将跳跃和偏度纳入风险平价。 | 纳指下跌段与平均波动分别观察。 |
| [1902.05710 · Constrained Risk Budgeting Portfolios](https://arxiv.org/abs/1902.05710) | 分析带权重约束的风险预算求解。 | 长仓、现金和上限作为结构约束。 |
| [1503.08013 · A Robust Statistics Approach to Minimum Variance Portfolio Optimization](https://arxiv.org/abs/1503.08013) | 用稳健协方差估计构造最小方差组合。 | 少标的研究先与简单比例对照。 |
| [2601.15597 · Neural Nonlinear Shrinkage of Covariance Matrices](https://arxiv.org/abs/2601.15597) | 用神经估计与非线性收缩优化最小方差。 | 保留为将来扩展资产池时的候选。 |
| [2507.01918 · End-to-End Large Portfolio Optimization](https://arxiv.org/abs/2507.01918) | 联合估计收益动态和协方差清洗。 | 小样本优先在现有配置中做消融。 |
| [2609.07946 · Simple Dynamic Stock/Bond/Gold Portfolios](https://arxiv.org/abs/2609.07946) | 将黄金纳入股债组合，比较动态和固定配比。 | 本项目缺少同口径债券腿，先保留黄金/权益的固定配比基准。 |
| [1806.07623 · Measuring the response of gold prices to uncertainty](https://arxiv.org/abs/1806.07623) | 用分位数方法研究黄金和不确定性的状态依赖。 | 不把黄金避险作用视为固定参数。 |
| [2103.00395 · Scale matters](https://arxiv.org/abs/2103.00395) | 比较黄金、股票与比特币在日周月上的波动和可预测性。 | 滞后周更与日线计算单独记时间。 |

## 样本外验证与过拟合（4 篇）

| 论文 | 作者研究 | GoldTrend 对照或用途 |
| --- | --- | --- |
| [1602.06186 · Noise Fit, Estimation Error and a Sharpe Information Criterion](https://arxiv.org/abs/1602.06186) | 研究样本内最优夏普的估计偏差。 | 同报登记的全部候选与训练冻结结果。 |
| [2501.03938 · In-Sample and Out-of-Sample Sharpe Ratios for Linear Predictive Models](https://arxiv.org/abs/2501.03938) | 刻画线性策略内外样本夏普差。 | 不用训练夏普作未来收益承诺。 |
| [2505.06383 · The bias of IID resampled backtests for rolling-window mean-variance portfolios](https://arxiv.org/abs/2505.06383) | 研究独立同分布重采样在滚动配置中的偏差。 | 保留连续日期块，写明区间没有覆盖策略搜索后的全部不确定性。 |
| [2608.23808 · Equity Strategy Backtesting: Luck or Edge?](https://arxiv.org/abs/2608.23808) | 组合多种事后稳健性诊断，并评估真实市场前向证据。 | 预登记三项新规则，保存全部结果及拒绝记录。 |
