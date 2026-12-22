import csv,io,sqlite3,html,datetime
from contextlib import closing
from model import S,NAMES
def reference(f,anchor):
    if not f.is_file():return {},'未找到 V5.0 账本'
    try:
        with closing(sqlite3.connect(f.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as c:
            c.execute('PRAGMA query_only=ON')
            data=dict(c.execute('SELECT date,equity FROM ledger WHERE date>=? ORDER BY date',(anchor,)))
            cfg=dict(c.execute('SELECT key,value FROM config'))
            if cfg.get('anchor')==anchor:data.setdefault(anchor,float(cfg['capital']))
        if anchor not in data or data[anchor]<=0:return {},'缺少共同起始日的 V5.0 权益'
        return {d:x/data[anchor]*100000 for d,x in data.items()},'已读取至 '+max(data)
    except Exception as e:return {},'只读失败 '+str(e)
def savecsv(root,name,rows,put):
    buf=io.StringIO();csv.writer(buf).writerows(rows)
    put(root/name,buf.getvalue(),'utf-8-sig')
def chart(rows):
    values=[x for r in rows for x in r[1:4] if x is not None]
    low=min(99990,min(values));high=max(100010,max(values));w=880
    def y(x):return 188-160*(x-low)/(high-low)
    out='<svg viewBox="0 0 980 228" role="img" aria-label="三账户归一化权益曲线">'
    for v in [low,100000,high]:
        out+=f'<path d="M83 {y(v)}h880" stroke="#cedbdf" /><text x="1" y="{y(v)+4:.1f}">{v:,.0f}</text>'
    for j,color in enumerate(['#8795a7','#136aaf','#00836a'],1):
        path='';last=False
        for i,r in enumerate(rows):
            if r[j] is None:last=False;continue
            x=83+w*i/max(1,len(rows)-1);z=y(r[j])
            path+=('L' if last else 'M')+f'{x:.2f} {z:.2f} '
            last=True
            if len(rows)<60:out+=f'<circle cx="{x}" cy="{z}" r="3" fill="{color}"/>'
        out+=f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2.5"/>'
    return out+f'<text x="80" y="219">{rows[0][0]}</text><text x="860" y="219">{rows[-1][0]}</text></svg>'
def write(root,rows,v50,put):
    anchor=rows[0]['day'];last=rows[-1];v,info=reference(v50,anchor)
    perf=[];orders=[['日期','账户','模式','信号日期','代码','计划份数','成交份数','开盘价','佣金及滑点']]
    books={k:[['日期','状态','权益','可用现金','应收分红','当日成本']+S] for k in 'AB'}
    for r in rows:
        a,b=r['state']['A'],r['state']['B'];d=r['day']
        perf.append([d,v.get(d),a['nav'],b['nav'],round(b['nav']-a['nav'],5),r['mode']])
        for k,label in [('A','V5.8'),('B','V6.4 B')]:
            obj=r['state'][k]
            books[k].append([d,r['mode'],obj['nav'],obj['cash'],sum(x for _,x in obj['due']),obj.get('fee',0)]+obj['q'])
            for deal in obj.get('deals',[]):orders.append([d,label,r['mode'],r['used']['source']]+deal)
    savecsv(root,'comparison.csv',[['日期','V5.0 同起点折算','V5.8','V6.4 B','短融方案增量','模式']]+perf,put)
    savecsv(root,'orders.csv',orders,put)
    for k in 'AB':savecsv(root,'V58.csv' if k=='A' else 'V64B.csv',books[k],put)
    cards=''
    for j,(label,color) in enumerate([('V5.0 黄金','#667387'),('V5.8 五资产','#136aaf'),('V6.4 B 短融','#00836a')],1):
        path=[r[j] for r in perf if r[j] is not None]
        if len(path)!=len(rows):line='数据未齐，暂不排名'
        else:
            peak=100000;dd=0.
            for val in path:peak=max(peak,val);dd=min(dd,val/peak-1)
            line=f'<b>{path[-1]:,.2f} 元</b>累计 {path[-1]/100000-1:+.3%}　最大回撤 {dd:.3%}'
        cards+=f'<section style="border-top:4px solid {color}"><strong style="color:{color}">{label}</strong><br>{line}</section>'
    pos=''
    for j,s in enumerate(S):
        pos+=f'<tr><td>{NAMES[j]} {s}</td>'+''.join(f'<td>{last["state"][k]["q"][j]:,}</td><td>{last["plan"][k][j]:+,}</td>' for k in 'AB')+'</tr>'
    count=sum(r['mode'] in ('BACKFILL','EX_REPLAY') for r in rows)
    doc=f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GoldTrend 模拟盘对比</title><style>
body{{max-width:1040px;margin:32px auto;padding:0 16px;background:#f1f5f7;color:#152e42;font:15px/1.7 'Microsoft YaHei',sans-serif}}
section,article{{background:white;padding:18px;border-radius:12px;margin:12px 0}} main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}}
b{{display:block;font-size:24px}} table{{width:100%;text-align:right;border-collapse:collapse}}td,th{{border-bottom:1px solid #dfe9eb;padding:5px}}td:first-child,th:first-child{{text-align:left}}
svg{{width:100%;font-size:14px;fill:#536a7b}}small{{color:#486070}}h2{{font-size:18px;margin:0}}
</style><body><h1>GoldTrend　模拟盘对比</h1>
{anchor} 至 {last['day']}　·　已结算 {len(rows)-1} 日　·　事后重算 {count} 日　·　仅模拟
<main>{cards}</main><article><h2>同起点权益曲线　｜　短融方案相对五资产 {perf[-1][4]:+,.2f} 元</h2>{chart(perf)}
<small>V5.0 按起始日权益折算至 10 万元，缺失日期留空。{html.escape(info)}。两条新曲线持仓相同时可能完全重合。</small></article>
<article><h2>持仓与下一开盘模拟计划　{last['nextday'] or '待次年日历'}　单位为份</h2>
<table><tr><th>资产</th><th>V5.8 持仓</th><th>计划变化</th><th>V6.4 B 持仓</th><th>计划变化</th></tr>{pos}</table>
<p>可用现金　V5.8　{a['cash']:,.2f} 元　　V6.4 B　{b['cash']:,.2f} 元</p>
<small>正数表示模拟买入，负数表示模拟卖出。采用下一交易日开盘代理成交，不连接券商。运行状态请看 health.json，数据不齐时本页保留上次成功结果。</small></article></body></html>"""
    put(root/'comparison.html',doc)
    return info
