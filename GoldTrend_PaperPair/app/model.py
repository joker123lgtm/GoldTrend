"""GoldTrend V5.8 meal10Fed & V6.4 B. Offline arithmetic only, no broker interface."""
from datetime import date
from statistics import stdev
from math import floor, ceil, sqrt, fsum, isfinite
from cash_rule import plan_cash

S=['518880','513100','510880','159985','511260','511360']
NAMES=['黄金','纳指','红利','豆粕','国债','短融']
GAPS=[.009960060285239011,.010834320965144193]
FEE=.00015
SLIP=.0002
CAPITAL=100000.
def check(ok,msg):
    if not ok: raise ValueError(msg)
def account():
    return dict(cash=CAPITAL,nav=CAPITAL,q=[0]*6,due=[],pending=False)
def initial():
    return dict(A=account(),B=account(),shadow=[dict(cash=50000.,q=0),dict(cash=50000.,q=0)])
def fee(q,p):
    return (max(5.,abs(q)*p*FEE)+abs(q)*p*SLIP) if q else 0.
def buy(q,p):
    return q*p+fee(q,p) if q>0 else 0.
def affordable(money,p):
    return max(0,floor(min((money-5)/(1+SLIP),money/(1+FEE+SLIP))/(p*100))*100)
def lot(x):
    return max(0,floor(x/100)*100)
def band(p,m):
    return floor(p*m+.5)/1000.
def week(d):
    return date.fromisoformat(d).isocalendar()[:2]
def targets(hist,changes,turn):
    # Each row is [day, six opens, six closes, volume in fund shares].
    d=[r[0] for r in hist]
    check(len(d)>=270,'预热数据不足')
    g,n=([r[2][j] for r in hist] for j in (0,1))
    i=len(d)-1
    while week(d[i])==week(d[-1]): i-=1
    def sigma(px):
        seq=px[i-60:i+1]
        return stdev(b/a-1 for a,b in zip(seq,seq[1:]))*sqrt(252)
    vg,vn=sigma(g),sigma(n)
    check(min(vg,vn)>0,'波动率为零')
    votes=sum(fsum(g[-a:])/a>fsum(g[-b:])/b for a,b in [(15,60),(20,80),(30,120),(40,150),(50,200)])/5
    gold=min(1.,votes*.12/vg)*min(vg,vn)/vg
    nas=(.5+.5*(n[-1]>n[-253])*min(1.,.15/vn))*min(vg,vn)/vn
    k=len(d)-1
    if not turn:
        while d[k][:7]==d[-1][:7]: k-=1
    weak=n[k]<fsum(n[k-125:k+1])/126 and n[k]<n[k-63]
    bp=sum(b for first,b in changes.items() if d[-64]<first<=d[-1])
    if weak and bp>0: nas*=.5
    return dict(target=[gold,nas],fed_bp=bp,weak=weak,votes=votes,sigma=[vg,vn],vol_date=d[i],month_end=d[k])
def planned(hist, state, changes, turn, ex=None):
    ex=ex or {}
    sig=targets(hist,changes,turn)
    p=[x-ex.get(s,{}).get('amount',0.) for x,s in zip(hist[-1][2],S)]
    check(min(p)>0,'参考价无效')
    upper=[band(x,1100) for x in p]
    lower=[band(x,900) for x in p]
    v=list(zip(*(r[3] for r in hist[-20:])))
    cap=[lot((fsum(y)/20 if j<2 else min(y))*.01) for j,y in enumerate(v)]
    a=state['A']; h=a['q']; nav=a['nav']; available=a['cash']
    orders=[]; limits=upper.copy(); shadow=[]; reserves=0.
    for j,t in enumerate(sig['target']):
        f=state['shadow'][j]; q=f['q']; c=f['cash']
        total=c+q*p[j]
        want=lot(total*t/p[j])-q if t==0 or abs(q*p[j]/total-t)>=.05 else 0
        req=min(cap[j],max(want,-cap[j]))
        if req>0:
            px=min(upper[j],ceil(p[j]*(1+GAPS[j])*1000-1e-9)/1000)
            req=min(req,affordable(c,px))
            if req:
                limits[j]=min(upper[j],floor(min((c-5)/(1+SLIP),c/(1+FEE+SLIP))/req*1000)/1000)
        shadow.append(req)
        need=min(cap[j],max(-cap[j],q+req-h[j]))
        reserves+=buy(need,limits[j])
        if need>0: need=min(need,affordable(available,limits[j]))
        orders.append(need)
        available-=buy(need,limits[j])
    room=max(0.,available-.15*nav)
    free=max(0.,a['cash']-reserves+sum(h[j]*p[j] for j in (2,3,4))-.15*nav)
    used=0.
    for j,w in [(2,.05),(3,.10),(4,None)]:
        budget=max(0.,.75*free-used)
        if w is not None: budget=min(w*nav,budget)
        aim=lot(budget/p[j])
        if not turn or (h[j] and (j!=4 or aim>0) and abs(budget-h[j]*p[j])<.03*nav): aim=h[j]
        aim=min(aim,lot(max(0.,free-used)/p[j]))
        qty=max(-cap[j],min(cap[j],aim-h[j]))
        if qty>0: qty=min(qty,affordable(room,upper[j]))
        room-=buy(qty,upper[j])
        used+=(qty+h[j])*p[j]
        orders.append(qty)
    b=state['B']; left=b['cash']; bq=[]
    for j,order in enumerate(orders):
        q=min(order,affordable(left,limits[j])) if order>0 else max(order,-b['q'][j])
        left-=buy(q,limits[j]); bq.append(q)
    short,_,note=plan_cash(free=max(0.,left),prior_nav=b['nav'],held=b['q'][5],
        pending_exit=b['pending'],slot=turn and len(hist)>=63,limit=upper[5],capacity=cap[5],
        commission=FEE,slippage=SLIP)
    check(left>=-1e-6 and left-buy(short,upper[5])>=-1e-6 and room>=-1e-6,'预留资金不足')
    return dict(source=hist[-1][0],signal=sig,turn=turn,ex=ex,shadow=shadow,A=orders+[0],B=bq+[short],
                constrained=bq!=orders,note=note,limit=limits,up=upper,down=lower,cap=cap)
def settle(st,plan,bar):
    day,op,close,vol=bar
    check(day>plan['source'] and plan['turn']==(day[:7]!=plan['source'][:7]),'信号时序或月初标志错误')
    def fill(j,q):
        if vol[j]<=0 or (q>0 and (op[j]>=plan['up'][j]-1e-9 or op[j]>plan['limit'][j]+1e-9)) or (q<0 and op[j]<=plan['down'][j]+1e-9):
            return 0
        return q
    for j,f in enumerate(st['shadow']):
        q=fill(j,plan['shadow'][j])
        f['cash']-=q*op[j]+fee(q,op[j]); f['q']+=q
        check(f['cash']>=-1e-6 and f['q']>=0,'信号账户余额异常')
    for key in ['A','B']:
        a=st[key]; h=a['q']; cost=0.; deals=[]; added=0.
        for s,e in plan['ex'].items():
            value=h[S.index(s)]*e['amount']
            if value: a['due'].append([e['pay'],value]); added+=value
        for j,want in enumerate(plan[key]):
            q=fill(j,want)
            c=fee(q,op[j]); cost+=c
            h[j]+=q; a['cash']-=q*op[j]+c
            if want: deals.append([S[j],want,q,op[j],c])
        paid=sum(x for d,x in a['due'] if d<=day)
        a['due']=[i for i in a['due'] if i[0]>day]
        a['cash']+=paid
        a['pending']=bool(key=='B' and h[5] and plan['note']=='restore_cash')
        a['nav']=a['cash']+sum(x for _,x in a['due'])+sum(z*c for z,c in zip(h,close))
        check(isfinite(a['nav']) and a['nav']>0 and a['cash']>=-1e-6 and min(h)>=0 and all(z%100==0 for z in h) and h[5] in (0,100),'持仓或现金异常')
        a.update(fee=cost,deals=deals,paid=paid,ex=added)
    return st
