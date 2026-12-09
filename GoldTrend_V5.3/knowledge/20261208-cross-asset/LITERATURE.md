# GoldTrend 跨资产文献阅读笔记

## 1. Moskowitz、Ooi 与 Pedersen（2012），Time Series Momentum

**原文。** 第 2 至 4 节以 58 个流动性较高的股指、外汇、商品及债券期货或远期合约研究时间序列动量。组合示例根据此前 12 个月的超额收益方向取多或空，并用滞后估计波动率标准化风险。结论来自该跨市场样本及交易结构。[期刊](https://doi.org/10.1016/j.jfineco.2011.11.003) · [存档全文](papers/moskowitz-ooi-pedersen-2012.pdf)

**GoldTrend 应用。** 固定一个简单的长期趋势规则，与进攻仓买入持有比较。记录 ETF 的现金、费用和交易约束。论文中的期货超额收益、多空侧和风险分配与人民币现货 ETF 的长仓约束不同，相关参数需预登记。

## 2. Hurst、Ooi 与 Pedersen（2017），A Century of Evidence on Trend-Following Investing

**原文。** 构建多市场组合，汇总较短、中等和较长期回看期的趋势，按预估风险分配头寸，在多个年代及传统组合的压力期展示结果，并模拟交易成本。[作者资料与发表信息](https://www.aqr.com/Insights/Research/Journal-Article/A-Century-of-Evidence-on-Trend-Following-Investing) · [存档全文](papers/hurst-ooi-pedersen-2017.pdf)

**GoldTrend 应用。** 对 80/20 组合报告逐年损益、压力期相关性和最深回撤，记录压力期由哪条资产腿造成。论文的长期多市场结果无法单独判定两个候选权益 ETF 的贡献。

## 3. Moreira 与 Muir（2016 工作论文，2017 期刊），Volatility-Managed Portfolios

**原文。** 方法用上一期估计的已实现方差倒数缩放因子收益，公式可写作 $f^{\sigma}_t=c f_t/\widehat{\sigma}^{\,2}_{t-1}$，其中 $c$ 是缩放常数。工作论文研究高波动是否足以预示更高后续预期收益，以补偿当时的风险。[NBER 原文及版本](https://www.nber.org/papers/w22208) · [存档全文](papers/moreira-muir-NBER-w22208.pdf)

**GoldTrend 应用。** 现有目标波动率使用估计标准差的倒数并设仓位约束。优先继续做固定等仓位与动态控制的样本外对照。缩放参数只由训练段产生，验证段冻结。

## 4. Bailey、Borwein、López de Prado 与 Zhu，The Probability of Backtest Overfitting

**原文。** 作者用组合对称交叉验证（CSCV）切分多个策略的收益矩阵，考察样本内排名第一的候选在互补集合中落到中位数以下的频率。该频率用于估计回测过拟合概率。[期刊信息](https://doi.org/10.21314/JCF.2016.322) · [存档作者稿](papers/bailey-et-al-pbo.pdf)

**GoldTrend 应用。** 登记所有实际比较过的产品、权重、趋势规则和成本场景。回放使用按时间顺序的训练与验证，另保留独立前向记录。没有完整候选收益矩阵时，报告试验计数和选择条件。

## 5. Lettau 与 Madhavan（2018），Exchange-Traded Funds 101 for Economists

**原文。** 工作论文第 6 页解释 ETF 的申赎套利与基础证券估值的区别。异步交易或使用较旧基础证券报价会产生市价与公告净值的偏离。文中用美国交易的日本股票 ETF 举例。[NBER 原文及版本](https://www.nber.org/papers/w24250) · [存档全文](papers/lettau-madhavan-NBER-w24250.pdf)

**GoldTrend 应用。** 513100 的成交、净值归属、净值公示与美股开收盘分别记时间。净值公示时间缺失时只做归属日描述。可用溢价的回测必须能验证该数据在下单时已可见。

## 待补全文

Asness、Moskowitz 与 Pedersen（2013），*Value and Momentum Everywhere*。已核对期刊摘要。作者报告同类动量策略在多个市场存在共同风险。拟用于设计压力期相关性检查。此次 NYU 全文直链下载因证书校验失败，原始清单保留错误。[出版方摘要](https://doi.org/10.1111/jofi.12021)

## 《江达小记》正文与应用

- 《量化交易学习（五十一）backtrader 多周期回测（1）多数据源》的案例把 513180 的分钟线与日线一并输入 `Cerebro`，正文结尾说明 3 月 5 日 9:30 使用 3 月 4 日日线。**项目应用**是给每条净值、海外收盘和 FX 分别记录可见时点，盘前只连接到已经结束且已发布的数据。[本地 Markdown 正文](<../江达小记/20240417_量化交易学习（五十一）backtrader多周期回测（1）多数据源.md>)
- 《量化交易学习（四十三）backtrader 文档——交易日历》列出 `TradingCalendarBase._nextday` 与 `schedule`，并展示数据源可覆写全局日历。**项目应用**是中国场内交易日决定 ETF 可成交性，海外日历用于基础指数可见性和计价线索，标的级停复牌单独记事件。停牌日可以按已知价格估值，同时阻止成交。[本地 Markdown 正文](<../江达小记/20240315_量化交易学习（四十三）backtrader文档——交易日历.md>)
