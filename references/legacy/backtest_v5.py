import argparse
from pathlib import Path
import numpy as np
import pandas as pd

def run(path,out):
 d=pd.read_csv(path,parse_dates=['date']).sort_values('date').set_index('date'); assert d.index.is_unique and d.notna().all().all(); assert (d[['open','high','low','close']]>0).all().all(); assert (d.low<=d[['open','close']].min(axis=1)).all() and (d.high>=d[['open','close']].max(axis=1)).all()
 c=d.close; dates=d.index; o=d.open.to_numpy(); cl=c.to_numpy(); volume=d.volume.to_numpy(); v=c.pct_change().rolling(60).std()*np.sqrt(252); votes=pd.concat([(c.rolling(a).mean()>c.rolling(b).mean()).astype(float) for a,b in [(15,60),(20,80),(30,120),(40,150),(50,200)]],axis=1).mean(axis=1)
 targets={'hold':c*0+1,'MA20_60':(c.rolling(20).mean()>c.rolling(60).mean()).astype(float),'fixed60':c*0+.6,'ensemble':votes}
 for risk in [.10,.125,.15,.175,.20]:targets[f'vol{risk*100:g}']=votes*(risk/v).clip(upper=1)
 for band in [.05,.10,.15]:targets[f'vol15_band{band*100:g}']=targets['vol15']
 targets['vol15_weekly']=targets['vol15']
 def sim(w,idx,fee,slip,band,weekly,delay,capital):
  cash=float(capital); q=0; eq=[]; trades=[]; cost=0.; blocked=0; expo=[]; wt=w.to_numpy()
  for j,i in enumerate(idx):
   t=wt[i-delay]; nav=cash+q*o[i]; eligible=not weekly or j==0 or dates[i].isocalendar()[:2]!=dates[i-1].isocalendar()[:2]
   if eligible and np.isfinite(t) and abs(q*o[i]/nav-t)>=band:
    delta=int(nav*t/o[i]/100)*100-q
    # Conservative limit-at-open block; no use of today's high/low for deciding orders.
    up=np.floor(cl[i-1]*1.10*1000+.5)/1000; down=np.floor(cl[i-1]*.90*1000+.5)/1000
    if delta and (volume[i]<=0 or (delta>0 and o[i]>=up-1e-9) or (delta<0 and o[i]<=down+1e-9)):blocked+=1;delta=0
    # Opening print is a proxy, slippage is a separate execution-cost debit, not a fictitious fill price.
    if delta>0:
     delta=min(delta,max(0,int((cash-5)/(o[i]*(1+fee+slip))/100)*100))
     while delta>0 and delta*o[i]*(1+slip)+max(5,delta*o[i]*fee)>cash:delta-=100
    if delta:
     f=max(5,abs(delta)*o[i]*fee); s=abs(delta)*o[i]*slip; cash-=delta*o[i]+f+s; q+=delta;cost+=f+s;trades.append((dates[i],delta,o[i],f,s,t,cash,q))
   assert cash>=-1e-6 and q>=0
   eq.append(cash+q*cl[i]);expo.append(q*cl[i]/eq[-1])
  a=np.r_[capital,eq];r=np.diff(a)/a[:-1];years=(dates[idx[-1]]-dates[idx[0]]).days/365.25
  m=dict(cagr=(a[-1]/capital)**(1/years)-1,ret=a[-1]/capital-1,dd=(a/np.maximum.accumulate(a)-1).min(),sharpe=r.mean()/r.std()*np.sqrt(252),trades=len(trades),cost=cost,exposure=np.mean(expo),blocked=blocked)
  return m,pd.Series(eq,index=dates[idx]),pd.DataFrame(trades,columns=['date','quantity','open_proxy','commission','slippage_cost','target','cash','shares'])
 out.mkdir(parents=True,exist_ok=True);rows=[];curves={}
 for period,start,end in [('full','2015','2027'),('early','2015','2018'),('mid','2018','2024'),('late','2024','2027'),('recent','2026','2027')]:
  idx=np.flatnonzero((dates>=start)&(dates<end))
  for name,w in targets.items():
   band=float(name.split('band')[1])/100 if 'band' in name else .05
   for scenario,fee,slip,delay,capital in [('base',.00015,.0002,1,100000),('stress',.0003,.001,1,100000),('delay',.00015,.0002,2,100000),('small',.00015,.0002,1,10000)]:
    m,e,t=sim(w,idx,fee,slip,band,'weekly' in name,delay,capital);rows.append(dict(period=period,strategy=name,scenario=scenario,**m))
    if period=='full' and scenario=='base':curves[name]=e;t.to_csv(out/f'{name}_trades.csv',index=False)
 df=pd.DataFrame(rows);df.to_csv(out/'metrics.csv',index=False);pd.DataFrame(curves).to_csv(out/'equity.csv');print(df.query("period=='full' and scenario=='base'").round(4).to_string(index=False));print(df.query("period=='full' and strategy=='vol15'").round(4).to_string(index=False));print(df.query("scenario=='base' and strategy in ['vol15','hold','fixed60','MA20_60']").pivot(index='strategy',columns='period',values='ret').round(4));print('last',dates[-1],votes.iloc[-1],v.iloc[-1],targets['vol15'].iloc[-1])
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--csv',default='518880_daily.csv');p.add_argument('--out',default='gold_v5_results');a=p.parse_args();run(a.csv,Path(a.out))
