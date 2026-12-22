"""Public data adapters. All time cutoffs are in China Standard Time."""
from datetime import date, timedelta, datetime, timezone
from email.utils import parsedate_to_datetime
from fractions import Fraction
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request,urlopen
from urllib.parse import urlsplit
from xml.etree import ElementTree
from pathlib import Path
from calendar import month_name
import hashlib, html, re, json, math
from model import S,check

CN=timezone(timedelta(hours=8))
DAY=timedelta(days=1)
SSE='https://www.sse.com.cn/disclosure/dealinstruc/closed/'
FED='https://www.federalreserve.gov/'
RSS=FED+'feeds/press_monetary.xml'
RATE=FED+'monetarypolicy/openmarket.htm'
ASOF='2026-12-11'
def now():
    return datetime.now(CN)
def days(first,last):
    while first<=last:
        yield first
        first+=DAY
def plain(t):
    return ' '.join(html.unescape(re.sub('<[^>]*>',' ',t)).split())
def sessions(page,year):
    block=re.search(str(year)+r'年休市安排.*?<table\b.*?</table>',page,re.S)
    check(block,'未取得上交所年度休市安排 '+str(year))
    closed=set()
    recs=re.findall(r'<tr\b.*?</tr>',block[0],re.S)
    for rec in recs:
        line=plain(rec)
        if '休市' not in line:continue
        part=line.split('休市')[0]
        mmdd=re.findall(r'(\d+)月(\d+)日',part)
        check(len(mmdd) in (1,2),'休市日期格式变化')
        a,b=[date(year,int(m),int(d)) for m,d in (mmdd[0],mmdd[-1])]
        if a>b and a.month==12 and b.month==1:a=date(year,1,1)
        check(a<=b and (b-a).days<16,'交易日历异常')
        closed.update(days(a,b))
    out=[d.isoformat() for d in days(date(year,1,1),date(year,12,31)) if d.weekday()<5 and d not in closed]
    check(230<=len(out)<=250 and '春节' in block[0] and '国庆' in block[0],'休市公告不完整')
    return out
def get(url):
    req=Request(url,headers={'User-Agent':'Mozilla/5.0','Accept-Encoding':'identity'})
    with urlopen(req,timeout=22) as r:
        check(urlsplit(r.geturl()).netloc==urlsplit(url).netloc and r.geturl().startswith('https://'),'数据源重定向异常')
        data=r.read(4000001)
        check(0<len(data)<=4000000,'数据大小异常')
        return data
class Fetch:
    def __init__(self,folder):
        self.path=folder
        self.info={}
    def __call__(self,name,url):
        raw=get(url)
        self.path.mkdir(parents=True,exist_ok=True)
        (self.path/name).write_bytes(raw)
        self.info[name]=dict(url=url,time=now().isoformat(),sha256=hashlib.sha256(raw).hexdigest())
        return raw.decode('utf-8-sig','replace')
def symbol(s):
    return ('sz' if s.startswith('1') else 'sh')+s
def prices(content,s,source):
    raw=json.loads(content)
    if source=='sina':
        items=((r['day'],r['open'],r['high'],r['low'],r['close'],r['volume']) for r in raw)
    else:
        items=((r[0],r[1],r[3],r[4],r[2],r[5]) for r in raw['data'][symbol(s)]['day'])
    z={}
    for day,o,h,l,c,v in items:
        day=day[:10]
        check(day==date.fromisoformat(day).isoformat() and day not in z,s+' 日期重复')
        o,h,l,c,v=map(float,[o,h,l,c,v])
        check(all(map(math.isfinite,(o,h,l,c,v))) and v>=0 and 0<l<=min(o,c)<=max(o,c)<=h,s+' 行情异常')
        z[day]=[o,h,l,c,round(v*(1 if source=='sina' else 100))]
    return z
def quote(s,dates,prior,fetch):
    code=symbol(s)
    length=max(65,len(dates)+20)
    sources={'sina':'https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol='+code+'&scale=240&ma=no&datalen='+str(length),
             'tencent':'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param='+code+',day,,,'+str(length)+','}
    found={}; errors={}
    for src,url in sources.items():
        try:
            a=prices(fetch(src+s,url),s,src)
            check(all(d in a for d in dates),'行情未齐 '+dates[-1])
            found[src]=a
        except Exception as e:errors[src]=str(e)
    check(found,s+' 行情缺失 '+str(errors))
    if len(found)==2:
        for d in dates:
            check(max(abs(a-b) for a,b in zip(found['sina'][d][:4],found['tencent'][d][:4]))<=.00100001,s+' 四价冲突 '+d)
    a=next(iter(found.values()))
    if prior[0] in a:
        check(abs(a[prior[0]][3]-prior[2][S.index(s)])<=.00100001,s+' 历史收盘发生变化')
    return a,'+'.join(found)
def corporate(page,s):
    check(s in page and '除息日' in page and '折算日' in page,s+' 分红页结构变化')
    check('暂无分红' in page or '派现金' in page,s+' 分红表内容异常')
    result={}
    for tr in re.findall('<tr\\b.*?</tr>',page,re.S|re.I):
        t=[plain(x) for x in re.findall('<td[^>]*>(.*?)</td>',tr,re.S|re.I)]
        if len(t)<2 or not re.fullmatch(r'\d{4}年',t[0]):continue
        if t[1]<=ASOF and (len(t)<5 or t[2]<=ASOF):continue
        check(len(t)==5 and s in ['510880','511260'],'发现新增拆分、分红或异常公告，请核对 '+s)
        e=date.fromisoformat(t[2]).isoformat()
        p=date.fromisoformat(t[4]).isoformat()
        m=re.fullmatch(r'每([\d.]+)份派现金([\d.]+)元',t[3].replace(' ',''))
        check(m and p>=e and e not in result,s+' 分红信息需复核')
        result[e]=dict(pay=p,amount=float(m[2])/float(m[1]))
        check(0<result[e]['amount']<10,s+' 派息额异常')
    return result
def feed_changes(fetch,cutoff):
    raw=fetch('Fed.xml',RSS)
    check('<!DOCTYPE' not in raw.upper(),'异常 XML')
    posts=[]
    for item in ElementTree.fromstring(raw).findall('channel/item'):
        if item.findtext('title','').strip().lower()!='federal reserve issues fomc statement':continue
        time=parsedate_to_datetime(item.findtext('pubDate')).astimezone(CN)
        check(time<=now()+timedelta(minutes=10),'美联储时间异常')
        d=time.date() if time.hour<15 else time.date()+DAY
        link=item.findtext('link','').strip()
        check(link.startswith(FED+'newsevents/pressreleases/monetary'),'声明链接异常')
        posts.append((d.isoformat(),link))
    check(posts and min(d for d,_ in posts)<=cutoff and (now().date()-date.fromisoformat(max(d for d,_ in posts))).days<=65,'美联储公告断档')
    out={}
    for d,url in posts:
        if d<=cutoff:continue
        text=plain(fetch('fed-'+d+'.html',url))
        m=re.search(r'(raise|lower|maintain|keep) the target range for the federal funds rate(?: by (\d+(?:/\d+|\.\d+)?) percentage point)?',text,re.I)
        check(m,'未知政策声明 '+d)
        op=m[1].lower()
        out[d]=0 if op in ('keep','maintain') else int(Fraction(m[2])*100)*(1 if op=='raise' else -1)
    return out
def rate_table(page):
    out={}
    for y,t in re.findall(r'<h4[^>]*>\s*(20\d\d)\s*</h4>.*?<table\b[^>]*>(.*?)</table>',page,re.S):
        if int(y)<2026:continue
        for row in re.findall('<tr[^>]*>(.*?)</tr>',t,re.S):
            cells=[plain(x) for x in re.findall('<td[^>]*>(.*?)</td>',row,re.S)]
            if not cells:continue
            m,d=cells[0].split()[:2]
            day=date(int(y),'_ January February March April May June July August September October November December'.split().index(m),int(d.strip('*'))).isoformat()
            out[day]=int(cells[1] or 0)-int(cells[2] or 0)
    check(out.get('2026-12-10')==25,'政策表缺少历史锚点')
    return {d:b for d,b in out.items() if d>ASOF}
def policy(fetch,cutoff):
    try:return feed_changes(fetch,cutoff),'Fed RSS'
    except Exception as first:
        try:return rate_table(fetch('rates.html',RATE)),'Fed Open Market (effective date)'
        except Exception as second:raise RuntimeError('美联储更新失败 '+str(first)+' / '+str(second)) from second
def refresh(hist,dates,fetch):
    def one(s):
        q,src=quote(s,dates,hist[-1],fetch)
        actions=corporate(fetch('east'+s,'https://fundf10.eastmoney.com/fhsp_'+s+'.html'),s)
        return q,src,actions
    with ThreadPoolExecutor(3) as pool:
        rates=pool.submit(policy,fetch,hist[-1][0])
        rows=list(pool.map(one,S))
        changes,method=rates.result()
    actions={}
    for s,(_,_,events) in zip(S,rows):
        for d,v in events.items():actions.setdefault(d,{})[s]=v
    bars=[]
    for d in dates:
        bar=[d]+[[r[0][d][i] for r in rows] for i in [0,3,4]]
        check(all(v>0 for v in bar[3]),d+' 有零成交量，核对停牌或行情状态')
        bars.append(bar)
    return bars,changes,actions,dict(policy=method,quotes={s:r[1] for s,r in zip(S,rows)})
