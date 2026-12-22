"""Generate standalone HTML for all M02 registered comparisons. No external scripts."""
import csv
import json
from math import ceil, floor
from medical_group_20261219 import RULES, PIN, CAPITAL, PAIRS
from medical_data_20261219 import require, START


def curve(left,right,dates):
    lo = min(-2,floor(min(left+right)/2)*2)
    hi = max(2,ceil(max(left+right)/2)*2)
    def x(i):
        return 62+880*i/(len(dates)-1)
    def y(t):
        return 22+186*(hi-t)/(hi-lo)
    lines = ['<svg viewBox="0 0 960 250" role="img" aria-label="两条策略扣费后累计收益，单位为百分比">']
    for v in sorted({lo,0,hi}):
        lines.append(f'<path stroke="#c2ced5" d="M62 {y(v)} h880"/><text x="52" y="{y(v)+5}" text-anchor="end">{v}%</text>')
    for i,d in enumerate(dates):
        if i and d[:4]!=dates[i-1][:4]:
            lines.append(f'<text x="{x(i)}" y="235">{d[:4]}</text>')
    for seq,color,width in [(right,"#ad6215",3.6),(left,"#007369",1.9)]:
        coords = " ".join(f"{x(i):.2f},{y(t):.2f}" for i,t in enumerate(seq))
        lines.append(f'<polyline stroke="{color}" stroke-width="{width}" fill="none" points="{coords}"/>')
    return "".join(lines)+"</svg>"


def view(folder):
    report = json.loads((folder/"summary.json").read_bytes())
    require(report["protocol"]==PIN,"wrong run")
    metrics = report["metrics"]
    data = {}
    for k in RULES:
        with (folder/f"normal_{k}_daily.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        dates = [START]+[r["day"] for r in rows]
        data[k] = [0]+[(float(r["nav"])/CAPITAL-1)*100 for r in rows]
    html = ["""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>M02 医药策略配对复核</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f6;color:#162f43;font:16px/1.65 "Microsoft YaHei",sans-serif}
main{max-width:1080px;margin:auto;padding:3vw}header{border-top:5px solid #007369;padding-top:20px}
small{color:#506779;letter-spacing:.06em}h1{line-height:1.2;margin:15px 0}
details{background:white;border:1px solid #d7e0e6;margin:14px 0;border-radius:10px}
summary{cursor:pointer;padding:18px 22px;font-weight:600}summary:hover{background:#eef8f7}
b{color:#007369}em{font-style:normal;color:#99550d}section{padding:0 22px 15px}
div{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #d7e0e6;text-align:right;padding:8px}th:first-child,td:first-child{text-align:left}
svg{display:block;width:100%;min-width:540px}text{fill:#506779;font-size:15px}p{font-size:15px}
</style><main><header><small>GOLDTREND　/　V7.0　　2026.12.19</small>
<h1>医药策略配对复核</h1>
<p>2021-12-10 至 2026-12-11　·　1,212 个交易日　·　每组独立 10 万元　·　已探索样本</p></header>
<p>展开各组查看扣费后的累计收益。每张图使用独立纵轴。年化差为候选减对照，单位为百分点。水下期为连续低于前高的交易日，含期末未恢复的区间。股票按 5% 建仓，其余候选最高 30%。</p>"""]
    for a,b in ("VM","LF","XG","AM","HM","RM","DV","DM"):
        p = report["pairs"][a+"-"+b]
        status = "通过" if p["passed"] else "未通过"
        html.append(f"""<details {'open' if a=='V' else ''}><summary><b>{a} {RULES[a]}</b> 与
<em>{b} {RULES[b]}</em>　年化差 {100*p['delta']['normal']:+.4f}　·　{status}</summary>
<section><div><table><tr><th>策略</th><th>扣费年化</th><th>最大回撤</th><th>最长水下期</th><th>平均仓位</th><th>成交笔数</th><th>交易费 / 元</th><th>高成本年化</th></tr>""")
        for k in (a,b):
            m = metrics["normal"][k]
            html.append(f"""<tr><td>{RULES[k]}</td><td>{m['cagr']:+.4%}</td><td>{m['max_drawdown']:.2%}</td>
<td>{m['underwater_sessions']}</td><td>{m['avg_weight']:.2%}</td><td>{m['trades']}</td>
<td>{m['cost']:.2f}</td><td>{metrics['expensive'][k]['cagr']:+.4%}</td></tr>""")
        html.append("</table></div><div>"+curve(data[a],data[b],dates)+"</div>")
        lo,hi = p["ci"]
        html.append(f"<p>五段中胜出 {p['wins']} 段。校正后的年化差区间为 [{100*lo:+.2f}, {100*hi:+.2f}] 个百分点。")
        if data[a]==data[b]:
            html.append("两条净值路径完全重合，无法据此辨别排名方法的优劣。")
        else:
            html.append(f"剔除最有利的 63 日（{p['removed'][0]} 至 {p['removed'][1]}），其余原路径的累计收益差为 {100*p['remaining_return_delta']:+.2f} 个百分点。")
        html.append("</p></section></details>")
    html.append("<p>场外按历史净值及假定申赎费用估算。股票红利另预留 20%。日线无法证明开盘委托可成交。仅供研究。</p></main></html>")
    with (folder/"review.html").open("x",encoding="utf8") as f:
        f.write("".join(html))
