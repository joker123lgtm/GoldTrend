"""Generate standalone HTML audit sheets from the frozen Q01 or Q02 outputs."""
import argparse
import csv
from html import escape
import json
from replay_attribution import require,sha,STORE

RUN = STORE/'quality'/'runs'/'20261217T052800371110Z'
PIN = '80e3397c4fd2755a1ba21b21d01c7c69c94916ea77a231f31e8b93bc56a1225c'


def table(headers,rows):
    def row(data,typ):
        return '<tr>'+''.join(f'<{typ}>{escape(str(x))}</{typ}>' for x in data)+'</tr>'
    return '<div class="scroll"><table><thead>'+row(headers,'th')+'</thead><tbody>'+''.join(
        row(r,'td') for r in rows)+'</tbody></table></div>'


def section(title,summary,body):
    return f'<details><summary>{title}</summary><p>{summary}</p>{body}</details>'


def meter(label,a,b):
    return (f'<div class="meter"><span>{label}</span><div class="track">'
            f'<div style="width:{100*a/b:.2f}%"></div></div><b>{a:,} / {b:,}　{a/b:.2%}</b></div>')


Q02 = STORE/'quality'/'runs'/'20261217T064825184441Z'
Q02_SHA = 'bff14f1839cb086076dec2226cb85910940fe5be16f943d3dbab42d6383c043c'
EXPERIMENT = STORE/'quality'/'execution'/'20261217T064831432186Z'
EXPERIMENT_SHA = '0254e0765ed6d4ba31b517812b3916ae9aef932f510a51e87b4c90bf8b7eb913'
STATUS = {'match_single':'单源相符', 'match_multi':'多源相符', 'conflict':'同段价差',
          'late':'首格延迟', 'early':'提前出现', 'missing':'无首格', 'outside':'期外',
          'match':'相符'}


def opening_sections(report, orders):
    file = EXPERIMENT/'summary.json'
    require(sha(file)==EXPERIMENT_SHA, 'execution summary')
    stress = json.loads(file.read_bytes())
    require(stress['protocol'] in report['protocol'] and stress['g02']==report['g02'], 'Q02 references')
    evidence = report['opening']
    labels = [('open','普通开盘'), ('reopen','标记复牌'), ('all','全部')]
    groups = [(label,evidence['sessions'][key]) for key,label in labels]
    doc = '<article><h2>首个五分钟区间 · 2026 年</h2>'
    doc += table(['时段','品种日','多源相符','单源相符','同段价差','仅延迟','提前出现','无首格'],
                 [(label,group['n'],*(group['open_5m'].get(k,0) for k in
                   ('match_multi','match_single','conflict','late','early','missing'))) for label,group in groups])
    obs = evidence['orders']['2026']
    doc += (f'<p>三组 {obs["n"]} 笔模拟成交共涉及 {obs["symbol_days"]} 个品种日。'
            '仅比较普通开盘 09:35、标记复牌 10:35 结束的区间。单个来源迟到不会否决其他准时记录。</p></article>')
    doc += '<article><h2>若仅 12 月 1 日的纳指订单未成交</h2>'
    doc += table(['策略','常规年化','压力年化','年化差（百分点）','期末差额（元）','下一笔成交日'],
                 [(label,f"{stress['cases']['normal'][k]['cagr']:.4%}",
                   f"{stress['cases']['event'][k]['cagr']:.4%}",f"{v['delta']['cagr']*100:+.4f}",
                   f"{v['delta']['ending']:+,.2f}",(v['next_fund_fill'] or {}).get('day','—'))
                  for k,label in [('B','V5.8 重建'),('F','去掉加息减仓'),('S','单组均线'),('V','仅波动控仓')]
                  for v in [stress['event_effect']['event'][k]]])
    doc += '<p>按未成交后的现金和持仓逐日重算。12 月 2 日也有临停，次日价格仍是回放假设。</p></article>'
    doc += section('核对每笔 2026 年模拟成交的时段与价格',
        '首格量差为同时段不同来源的最大量与最小量之差。只有一个可比来源时留空。',
        table(['日期','规则','代码','数量','预期结束','五分钟','小时','首格量差（份）'],
              [(z['day'],z['rule'],z['symbol'],z['quantity'],z['expected_5m_end'],
                STATUS[z['open_5m']],STATUS[z['open_60m']],z['same_slot_qty_gap'] or '—')
               for z in sorted(orders,key=lambda v:v['day']) if z['opening_session']!='outside']))
    return doc


def build(q02=False):
    run,pin = (Q02,Q02_SHA) if q02 else (RUN,PIN)
    require(sha(run/'summary.json')==pin,'summary')
    x = json.loads((run/'summary.json').read_bytes())
    def read(name):
        require(sha(run/name)==x['files'][name],name)
        with (run/name).open(encoding='utf-8-sig') as file:
            return list(csv.DictReader(file))
    doc = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GoldTrend · 五年行情精度核对表</title>
<style>
*{box-sizing:border-box}body{background:#f2f4f2;color:#142e34;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;
font-variant-numeric:tabular-nums;margin:0}main{max-width:1040px;margin:auto;padding:32px 5% 65px}
header{border-top:4px solid #15665d;padding:24px 0}small{color:#35625f;letter-spacing:.06em}
h1,h2,p{margin:6px 0 12px}h1{font-size:clamp(25px,4vw,38px)}h2{font-size:19px}
article,details{background:white;padding:20px 24px;border:1px solid #d6dfdc;border-radius:10px;margin-bottom:14px}
.meter{display:grid;grid-template-columns:155px 1fr 184px;align-items:center;gap:10px;margin:12px 0}
.track{height:12px;background:#e5ece9;border-radius:2px}.track div{height:100%;background:#167467}
.meter:first-of-type .track div{background:#819891}b{text-align:right}p{color:#465c60}
summary{cursor:pointer;font-weight:650;font-size:16px;color:#115e56}details[open] summary{padding-bottom:10px}
.scroll{overflow:auto;max-height:490px}table{border-collapse:collapse;white-space:nowrap;font-size:14px;width:100%}
td,th{padding:8px 10px;border-bottom:1px solid #edf0ed;text-align:right}th{position:sticky;top:0;background:#e4efeb}
td:first-child,th:first-child{text-align:left}tr:hover td{background:#f8f4e6}footer{font-size:13px;color:#506667}
@media(max-width:660px){article,details{padding:14px}.meter{grid-template-columns:1fr auto;font-size:13px}.track{grid-column:1/3;grid-row:2}}
</style><main><header><small>GOLDTREND　/　V7.0　/　Q01　 · 　2026-12-17</small>
<h1>五年行情精度核对表</h1><p>2021-12-10 收盘至 2026-12-11　·　五只 ETF　·　历史数据核验</p>
<strong>245 笔模拟成交都能核对当日开盘价。现有行情仍无法证明当时有足量对手盘。</strong></header>"""
    orders = read('orders.csv')
    if q02:
        doc = doc.replace('Q01','Q02').replace('五年行情精度核对表','开盘核价与未成交压力测试')
        doc += opening_sections(x, orders)
    totals = x['daily']['total']
    doc += '<article><h2>日线核验覆盖</h2>'
    for key,label in [('old','原腾讯与新浪'),('strict','新增来源后严格通过')]:
        doc += meter(label,totals[key],totals['tradable'])
    doc += '<p>每个品种每日计一次。新增通过 941 项，原通过中 22 项转待查。单列 513100 拆分停牌日。</p>'
    doc += table(['代码','应有行情','原通过','新增','转待查','现通过','待查'],
                 [(s,v['tradable'],v['old'],v['added_strict'],v['held_out'],v['strict'],v['tradable']-v['strict'])
                  for s,v in x['daily']['symbols'].items()])+'</article>'
    doc += '<article><h2>沪市基金日收盘价与小时线末价不一致的比例</h2>'
    for k,txt in [('SH_before','7 月 6 日前'),('SH_after','7 月 6 日起')]:
        m = x['hours']['groups'][k]['close']
        doc += meter(txt,m['different'],m['observed'])
    doc += '<p>仅统计 2026 年。7 月 6 日起沪市基金改用收盘集合竞价。后两处均为 513100 盘中停牌至收市的日期。</p></article>'
    review = [r for r in read('review.csv') if r['tradable']=='True']
    flags = {'sina_zero':'新浪零量','yf_zero':'Yahoo 零量','yf_missing':'Yahoo 缺值','yf_invalid':'Yahoo 四价无效'}
    def price(r,k):
        return f"{int(r[k])/1000:.3f}" if r[k] else '—'
    doc += section('逐日查看 29 项待查记录','表内价格为元。差值以 0.001 元一档计。异常来源原值只用于定位问题。',
        table(['日期','代码','待查原因','腾讯开','Yahoo 开','腾讯收','Yahoo 收','四价最大差（档）'],
        [(r['day'],r['symbol'],flags.get(r['flags'],'Yahoo 价差'),price(r,'tx_open'),price(r,'yf_open'),
          price(r,'tx_close'),price(r,'yf_close'),r['yf_max_tick_gap'] or '—') for r in review]))
    doc += section('12 月 1 日复牌后 12 个五分钟区间','513100，按区间结束时刻对齐。量差为东方财富减新浪。时段总量无法代表复牌竞价可成交量。',
        table(['结束时间','新浪开','东财开','新浪（份）','东财（份）','量差（份）','Yahoo 量字段'],
              [(z['end'],price(z,'sina_open'),price(z,'em_open'),f"{int(z['sina_shares']):,}",
                f"{int(z['em_shares']):,}",f"{int(z['em_minus_sina']):+,}",f"{int(z['yf_shares']):,}")
               for z in read('aligned_513100.csv') if z['day']=='2026-12-01' and z['sina_shares']]))
    for rule,name in [('B','V5.8 重建'),('S','单组均线'),('V','仅波动控仓')]:
        group = [r for r in orders if r['rule']==rule]
        doc += section(f'{name} · {len(group)} 笔模拟成交',
            '数量为份，负值表示卖出。最细粒度仅指已有观测，临停标签仅覆盖 2026 年。末列表示同品种前 20 个交易日与待查项有重叠。',
            table(['日期','代码','数量','开盘代理价','一档影响（元）','最细观测','开市临停','窗口待查'],
               [(r['day'],r['symbol'],r['quantity'],price(r,'open_ticks'),r['one_tick_cny'],
                 {'day':'日线','60m':'小时','5m':'五分钟'}[r['resolution']],
                 {'True':'是','False':'未标记','':'—'}[r['halt_check_2026']],r['review_in_window'] or '—')
                for r in group]))
    return doc+'<footer>历史模拟使用开盘价代理。多数据源与重复时间窗口不增加独立样本。本页仅含离线研究数据。</footer></main></html>'


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--q02',action='store_true',help='include synchronized opening and stress results')
    args = parser.parse_args()
    dest = STORE/'quality'/('GoldTrend_V7.0_开盘复牌与成交压力_20261217.html' if args.q02 else 'GoldTrend_V7.0_行情精度核对表_20261217.html')
    content = build(args.q02)
    if not dest.exists():
        with dest.open('x',encoding='utf8',newline='') as f:
            f.write(content)
    require(dest.read_text(encoding='utf8')==content,'prior rendering differs')
    print(dest,sha(dest))
