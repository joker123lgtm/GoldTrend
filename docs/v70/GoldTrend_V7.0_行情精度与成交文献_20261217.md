# GoldTrend V7.0 · Q01 行情精度与成交文献

2026-12-17 北京时间 · 12 篇论文 · [数据精度与成交核验登记](GoldTrend_V7.0_数据精度与成交核验登记_20261217.md) · [五分钟核验补充登记](GoldTrend_V7.0_五分钟交叉核验补充登记_20261217.md)

**先补能辨别成交与否的数据。** 对 513100，最有价值的是复牌竞价成交量、订单时序和分价量。仅增加日线来源可以交叉核价，无法确定某一笔订单能否排到。对黄金和跨市场价格，优先保存同一时刻可见的价格、汇率和净值版本。数据核验若改变某笔委托的可成交判断，才需要另行登记并在相同条件下重算 V5.8 和简单对照的扣费收益与风险。

以下按期刊卷期年份列出，以刊方摘要、公开正文摘录及机构解读可核实的内容为限。文中样本与数字均来自相应研究，不能用作 GoldTrend 的成交参数。表格末列是本项目的建议字段和核验方法，具体准入条件以登记文件为准。

## 一、数据是否可信，信号形成时能否看到

| 论文 | 原研究的方法、发现与边界 | 项目字段与判断 |
|---|---|---|
| 1 · C. T. Brownlees、G. M. Gallo（2006），[Financial econometric analysis at ultra-high frequency: Data handling concerns](https://doi.org/10.1016/j.csda.2006.09.030)，Computational Statistics & Data Analysis | 在纽约证券交易所数据上研究异常成交、报价及聚合方式。错误报价或成交会缩短测得的显著变价间隔，改变自相关和模型估计。其异常值规则针对高频数据，不能直接用于删除 ETF 复牌跳空。 | 保留原始值、来源、时间、序号、最小价位、复权状态、异常原因及原始文件哈希。重复时标先核序号，异常跳变先查停牌、分红及份额拆并。异常记录单列并保留原值。 |
| 2 · Yacine Aït-Sahalia、Per A. Mykland、Lan Zhang（2005），[How Often to Sample a Continuous-Time Process in the Presence of Market Microstructure Noise](https://doi.org/10.1093/rfs/hhi016)，The Review of Financial Studies | 研究微观结构噪声对方差估计的影响。忽略噪声时，最优采样频率可能有限。显式建模噪声有助于利用更密集观测。理论对象是波动估计，未给出普适的最佳分钟数。 | 保留逐笔记录和聚合区间起止、时标方向、交易时段、有效成交数与总量。先对齐交易时段再比较分钟、小时和日线，零量占位不作为成交。多个频率共享同一市场日。 |
| 3 · Simon Jurkatis（2022），[Inferring trade directions in fast markets](https://doi.org/10.1016/j.finmar.2021.100635)，Journal of Financial Markets | 在作者使用的秒级时间戳样本中，搜索匹配成交的报价使交易方向误判较 Lee–Ready 算法约减半，并改善成本估计。研究对象是主动买卖方向，无法由此估计本地订单成交率。 | 记录交易所事件时间、接收时间、时区、精度、成交序号、报价序号。若同秒有多次更新又缺序号，主动方向标为未知，禁止用事后报价解释此前成交。 |
| 4 · Dean Croushore、Tom Stark（2001），[A real-time data set for macroeconomists](https://www.sciencedirect.com/science/article/pii/S0304407601000720)，Journal of Econometrics，DOI `10.1016/S0304-4076(01)00072-0`，[费城联储数据说明](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists) | 将当时可取得的美国主要宏观序列按季度保存版本，展示修订如何改变预测。季度版本不能说明某日某分钟是否已经发布。 | 记录指标所属期、原时区、首次发布时间、生效时刻、版本日期、本地首次见证时间、决策时间。历史回放须能证明该版本当时已发布。独立前向验证另需决策前本地见证。缺少时点依据的海外数据只作背景。 |

## 二、开盘价、集合竞价与订单能否成交

| 论文 | 原研究的方法、发现与边界 | 项目字段与判断 |
|---|---|---|
| 5 · Gao-Feng Gu、Fei Ren、Xiao-Hui Ni、Wei Chen、Wei-Xing Zhou（2010），[Empirical regularities of opening call auction in Chinese stock market](https://doi.org/10.1016/j.physa.2009.09.019)，Physica A | 研究 2003 年深市 22 只活跃股票。开盘集合竞价后的订单簿存在价格聚集，远离最优买卖价时各档平均量和订单数呈指数衰减。历史深市股票与沪市 ETF 复牌机制、深度均有差异。 | 分开记录开盘集合竞价、复牌集合竞价、连续竞价、收盘集合竞价。分别取竞价成交量与之后的各档深度，禁止把竞价后挂单量算作竞价时可得量。 |
| 6 · Andrew W. Lo、A. Craig MacKinlay、June Zhang（2002），[Econometric models of limit-order executions](https://www.sciencedirect.com/science/article/pii/S0304405X02001344)，Journal of Financial Economics，DOI `10.1016/S0304-405X(02)00134-4` | 用真实限价单和生存分析分别估计首次与全部成交时间。仅按价格首次触及限价或历史成交推测执行，均难以还原实际成交。其模型系数不直接适用于境内 ETF。 | 保存买卖方向、限价、委托份数、交易所接受时间、首笔及末笔成交时间、逐笔数量、撤单或到期时间。价格触及只能作为候选，首笔成交后仍要核对余量。 |
| 7 · Amber Anand、Mehrdad Samadi、Jonathan Sokobin、Kumar Venkataraman（2026），[Retail limit orders](https://doi.org/10.1093/rof/rfaf049)，Review of Finance，[期刊解读](https://revfin.org/retail-limit-orders/) | 研究 2020 年 5 月美国 19 家经纪商的逾 2,700 万笔散户股票委托。样本中超六成散户限价单持续至少 10 分钟。等待时间会影响成交机会，不能把这一样本的成交比例移植到境内复牌竞价。 | 同时记录有效期限、已成交份额、未成交份额、成交均价、显性费用和未成交机会成本。分别报告按委托笔数的全额成交率和按份额的成交率，保留未成交订单。 |
| 8 · Marie-Eve Lachance（2021），[ETFs’ high overnight returns: The early liquidity provider gets the worm](https://doi.org/10.1016/j.finmar.2020.100563)，Journal of Financial Markets | 结合美国 ETF 的买卖失衡和价差变化，研究开收盘微观结构怎样扭曲隔夜及日内收益。开盘或收盘竞价的可交易数量和下单冲击限制策略实现。 | 记录前收、开盘竞价成交价及量、首笔连续成交、同刻买卖价与当日收盘价。隔夜与日内损益分开核对，按实际持仓起点归因。不能用当日开盘后才建的仓位赚取前收至开盘的跳空。 |

## 三、跨时区 ETF 的估值误差

| 论文 | 原研究的方法、发现与边界 | 项目字段与判断 |
|---|---|---|
| 9 · Marie-Eve Lachance（2021），[The new ETF Rule: Rethinking intraday indicative values](https://doi.org/10.1016/j.frl.2020.101557)，Finance Research Letters | 在美国 ETF 盘中参考价值研究中，成分证券最近一笔成交可能陈旧，开盘附近尤其突出。论文比较基于最近成交和买卖中价的估值。即使每 15 秒发布一次参考值，也不能据此认定所有输入同样新鲜。 | 保存参考净值的估值时刻和发布时间、底层市场开闭状态、底层报价与汇率的各自时间。若美股休市或输入过旧，单列滞后估值偏离。中价只作估值诊断。 |
| 10 · Antti Petajisto（2017），[Inefficiencies in the Pricing of Exchange-Traded Funds](https://doi.org/10.2469/faj.v73.n1.7)，Financial Analysts Journal，[CFA Institute 摘要](https://rpc.cfainstitute.org/research/financial-analysts-journal/2017/inefficiencies-in-the-pricing-of-exchange-traded-funds) | 借助相近 ETF 的横截面价格控制底层估值陈旧问题。作者报告的典型价格偏离区间约 200 基点，调整后平均区间约 100 基点。区间宽度不代表单边可实现利润，论文策略收益为成本前口径。 | 对照同底层基金时同时记录基准、币种、估值时刻、汇率、申赎状态和份额折算。偏离区间不能直接设为 513100 的交易阈值。518880 与 159934 可复核方向，但同一市场波动只计一份。 |

## 四、如何避免从多轮回测中挑出偶然赢家

| 论文 | 原研究的方法、发现与边界 | 项目字段与判断 |
|---|---|---|
| 11 · Campbell R. Harvey、Yan Liu、Heqing Zhu（2016），[... and the Cross-Section of Expected Returns](https://doi.org/10.1093/rfs/hhv059)，The Review of Financial Studies | 对大量横截面因子探索进行多重检验研究，在其框架下提出新因子应超过 3.0 的 t 统计量门槛。该数值针对特定因子研究环境，不能替代时间序列策略的检验。 | 记录研究编号、所有候选、失败版本、观察时段、主指标、比较总数和校正范围。单轮校正无法消除早期试过的规则或看过的历史造成的选择偏差。 |
| 12 · Ryan Sullivan、Allan Timmermann、Halbert White（1999），[Data-Snooping, Technical Trading Rule Performance, and the Bootstrap](https://doi.org/10.1111/0022-1082.00163)，The Journal of Finance | 在已有 26 条技术交易规则基础上扩展候选集，使用 100 年道琼斯工业平均指数日数据和 White 的 Reality Check 自助法，考察从整个候选集中挑选规则的偏差。世纪长度的指数样本与五年 ETF 实盘约束差异明显。 | 保存同一交易日的完整候选收益、成本路径、基准、样本用途和重叠窗口。事前确定联合比较范围及重采样方法。只保存最佳均线或只重抽胜者会遗漏搜索代价。既有分块区间与该论文的整体检验须分别说明。 |

## 五、落实到取数与核验

### 按待证事实选择来源

1. **交易时段和官方开收盘定义**优先查对应交易所的当期规则、停复牌公告与交易状态记录。沪市在 [2023 年版第 4.1.3 条](https://www.sse.com.cn/lawandrules/sselawsrules2025/repeal/rules/c/c_20250612_10824490.shtml)适用期内，基金收盘价依最后一笔交易前一分钟的成交量加权均价确定，含末笔。按 [2026 年版第 4.1.1 至 4.1.3 条](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)，自 2026-07-06 起通常由收盘集合竞价形成，未形成或未举行时依规定回退，当日无成交沿用前收。日线收盘与末笔分时价不一致应先查形成方式。深市另查[深交所对应版本](https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html)。
2. **基金份额、分红和估值**优先查管理人的实施公告、结果公告、申赎清单和净值披露。保留登记日、除权日、到账日、精确折算比和舍入规则。未复权执行价与信号回看价分别保存，防止把拆并当收益。
3. **实际成交和市场容量**分开取证。市场状态、逐笔成交和订单簿以交易所或授权行情为先。具体订单的报入、撤回、拒绝和成交需核对对应回报。模拟盘没有真实报单时，只能研究假设成交条件。公开聚合行情用于交叉核验，共同上游不增加独立证据。
4. **跨市场与政策**优先查原发布机构的原始时间和历史版本。分别保存观测时间、发布时间、首次收到时间及修订版本。来源冲突时保留双方原值和原因，按来源、资产、交易阶段分组。缺失数据占用原分母，不能依利润高低或渠道多数替换历史值。

### 513100 复牌订单的待补证据

[国泰基金公告](https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-12-01/513100_20261201_6PLR.pdf)说明 2026-12-01 开市起停牌至 10:30。[上证公告（基金）〔2026〕3410 号](https://www.sse.com.cn/disclosure/announcement/general/c/c_20261201_10839633.shtml)另有盘中再次停牌至收市的安排，公告正文未给出精确时分秒。[上交所交易规则第 4.2.5 条](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)规定当日停牌前未成交的申报可参加复牌后交易，停牌时可报撤，复牌时对已接受的申报进行集合竞价。规则本身无法说明某笔模拟委托何时会被接受。

| 需要判断 | 仍需补齐的资料 | 证据不足时如何处理 |
|---|---|---|
| 当时能否参与竞价 | 交易状态变更时间、再次停牌时刻、适用申报方式、策略下单时间和交易所接受顺序 | 保留时序未知。不能把五分钟结束时标视为竞价成交时刻。 |
| 某价下能否全额成交 | 复牌撮合价与量、各价档有效申报、同价在先数量和撤单、委托自身数量与限价 | 仅有首价时标作价格核对。仅有整根成交量时最多提供该窗口总量上界，不能据此确认可得份数。 |
| 成交不足会损失多少 | 逐笔成交及费用、最终状态、剩余数量、事前选定的估值时点及可交易报价 | 区分确认未成交和缺少证据。只在情景分析中模拟零成交或部分成交，现金和持仓随之延续，不能见到下一日走势后再选补单价。 |

建议将**数据覆盖**与**执行结果**分列。数据覆盖按原始计划笔数和计划金额分别计算，缺失或冲突仍留在分母。对有完整终态的有效委托，份额成交率按成交总份数除以委托总份数计算，买卖取绝对量，全额成交率按全额成交笔数除以委托笔数计算。未知终态另报笔数和金额，已确认零成交保留在成交率分母。未成交机会成本按剩余数量、预先指定的评价价与决策参考价之差计算，买入取正方向、卖出取负方向，允许为负。若已通过持仓路径重放体现这项差异，归因时不再重复扣除。

相关研究见 [A02 成交可行性](GoldTrend_V7.0_主仓成交可行性复核_20261215.md)、[G01 跨市场与政策](GoldTrend_V7.0_近五年价格政策与泛化复核_20261217.md) 和 [G02 黄金换标](GoldTrend_V7.0_黄金趋势与换标复核_20261217.md)。
