"""Gold ETF daily research. Python 3.10+, pandas, numpy, akshare (for download)."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

SYMBOL='518880'
CAPITAL=100000
LOT=100

def load(path):
    if not path.exists():
        import akshare as ak
        d=ak.fund_etf_hist_em(symbol=SYMBOL,period='daily',start_date='20130729',end_date='20261207',adjust='')
        d=d.rename(columns={'日期':'date','开盘':'open','收盘':'close','最高':'high','最低':'low','成交量':'volume'})
        d[['date','open','high','low','close','volume']].to_csv(path,index=False,encoding='utf-8-sig')
    d=pd.read_csv(path).rename(columns={'日期':'date','开盘':'open','收盘':'close','最高':'high','最低':'low'})
    d['date']=pd.to_datetime(d.date); d=d.sort_values('date').set_index('date')
    for c in ['open','high','low','close']: d[c]=pd.to_numeric(d[c],errors='raise')
    if d.index.has_duplicates or not np.isfinite(d[['open','high','low','close']]).all().all() or (d[['open','high','low','close']]<=0).any().any() or (d.high<d[['open','close','low']].max(axis=1)).any() or (d.low>d[['open','close','high']].min(axis=1)).any(): raise ValueError('Invalid OHLC data')
    return d

def signals(d):
    p=d.close; ma=p.rolling(120).mean(); fast=p.rolling(20).mean(); slow=p.rolling(60).mean()
    tr=pd.concat([d.high-d.low,(d.high-p.shift()).abs(),(d.low-p.shift()).abs()],axis=1).max(axis=1)
    atr=tr.rolling(20).mean(); anchor=p.rolling(60).mean(); dev=p/anchor-1
    # Grid is a target exposure staircase around a trailing reference, not a per-lot order grid.
    fixed=np.sign(dev)*np.floor(abs(dev)/.03).clip(0,3)
    dyn=np.sign(dev)*np.floor(abs(dev)/(1.5*atr/anchor).clip(.015,.06)).clip(0,3)
    def weighted(k): return np.sign(k)*abs(k)*(abs(k)+1)/2
    s=pd.DataFrame(index=d.index)
    s['S0']=1.; s['S1']=(p>slow).astype(float); s['S2']=(fast>slow).astype(float)
    s['S3']=.5-fixed/6; s['S4']=.5-weighted(fixed)/12; s['S5']=.5-weighted(dyn)/12
    s['S6']=.65-.05*weighted(dyn) # 35%-95%; 35% core floor
    s['S7']=.50+np.where(p>ma,.15,0)-.05*weighted(dyn) # 20%-95%
    s.loc[ma.isna(),:]=np.nan
    return s.clip(0,1)

def backtest(d, targets, start, end, fee=.00015, minimum=5., slip=.0002):
    cash=CAPITAL; shares=0; fees=0.; turnover=0.; trades=[]; equity=[]; prev=None
    for date,r in d.loc[start:end].iterrows():
        w=targets.get(date,np.nan); op=float(r.open); close=float(r.close)
        if pd.notna(w) and (prev is None or abs(w-prev)>1e-9):
            goal=int((cash+shares*op)*w/op//LOT)*LOT; delta=goal-shares
            if delta>0:
                px=op*(1+slip)
                while delta>0 and delta*px+max(minimum,delta*px*fee)>cash: delta-=LOT
            elif delta<0: px=op*(1-slip)
            if delta:
                amount=abs(delta)*px; cost=max(minimum,amount*fee); cash-=delta*px+cost; shares+=delta; fees+=cost; turnover+=amount; trades.append((date,delta,px,cost,cash,shares))
            prev=w
        assert cash>=-1e-6 and shares>=0
        equity.append((date,cash+shares*close))
    e=pd.Series(dict(equity),dtype=float); ret=e.pct_change(); ret.iloc[0]=e.iloc[0]/CAPITAL-1
    peak=e.cummax().clip(lower=CAPITAL); years=max((e.index[-1]-e.index[0]).days/365.25,1/252)
    m={'return':e.iloc[-1]/CAPITAL-1,'cagr':(e.iloc[-1]/CAPITAL)**(1/years)-1,'max_drawdown':(e/peak-1).min(),'sharpe_rf0':ret.mean()/ret.std()*np.sqrt(252) if ret.std()>0 else np.nan,'trades':len(trades),'commission':fees,'turnover_over_initial':turnover/CAPITAL}
    return m,e,pd.DataFrame(trades,columns=['date','shares_delta','fill_price','commission','cash','shares'])

def run(d,out,synthetic=False):
    out.mkdir(parents=True,exist_ok=True); s=signals(d).shift(1); rows=[]
    windows=[('development','2015-01-01','2020-12-31'),('validation','2021-01-01','2023-12-31'),('holdout','2024-01-01','2026-12-07'),('full','2015-01-01','2026-12-07')]
    for name,start,end in windows:
        if len(d.loc[start:end])<2: continue
        curves={}
        for strategy in s:
            for scenario,fee,minimum,slip in [('base',.00015,5,.0002),('stress',.0003,5,.001)]:
                m,e,t=backtest(d,s[strategy],start,end,fee,minimum,slip)
                rows.append({'window':name,'strategy':strategy,'cost':scenario,'data':'synthetic' if synthetic else 'market_unadjusted',**m})
                if scenario=='base': curves[strategy]=e; t.to_csv(out/f'{name}_{strategy}_trades.csv',index=False)
        pd.DataFrame(curves).to_csv(out/f'{name}_equity.csv')
    results=pd.DataFrame(rows); results.to_csv(out/'metrics.csv',index=False); print(results.round(4).to_string(index=False))
    print('Output:',out.resolve())

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--csv',default='518880_daily.csv'); p.add_argument('--out',default='gold_results'); p.add_argument('--self-test',action='store_true'); a=p.parse_args()
    if a.self_test:
        rng=np.random.default_rng(42); idx=pd.bdate_range('2014-01-01','2026-12-07'); c=3*np.exp(np.cumsum(rng.normal(.00025,.012,len(idx)))); o=np.r_[c[0],c[:-1]]; d=pd.DataFrame({'open':o,'close':c,'high':np.maximum(o,c)*1.005,'low':np.minimum(o,c)*.995},index=idx); run(d,Path(a.out),True)
    else: run(load(Path(a.csv)),Path(a.out))
