# -*- coding: utf-8 -*-
"""
GoldTrend V5.2 Research Lab v0.2
Independent historical research only. Never reads/writes V5.0 paper.sqlite.
Signal at close t -> simulated execution at open t+1 (or later under delay stress).
"""
from __future__ import annotations
import argparse, math, json
from pathlib import Path
import numpy as np
import pandas as pd

PAIRS_V50 = [(15,60),(20,80),(30,120),(40,150),(50,200)]
CAPITAL=100_000.0
FEE_RATE=0.00015
MIN_FEE=5.0
SLIPPAGE=0.0002
LOT_SIZE=100
REBALANCE_BAND=0.05
ANNUAL_DAYS=252

def load_bars(path: Path) -> pd.DataFrame:
    d=pd.read_csv(path,parse_dates=["date"]).sort_values("date")
    cols=["date","open","high","low","close","volume"]
    missing=[c for c in cols if c not in d.columns]
    if missing: raise ValueError(f"缺少字段: {missing}")
    d=d[cols].copy().set_index("date")
    for c in cols[1:]: d[c]=pd.to_numeric(d[c],errors="raise")
    if d.index.has_duplicates or not d.index.is_monotonic_increasing: raise ValueError("日期重复或未升序")
    x=d.to_numpy(float)
    if not np.isfinite(x).all(): raise ValueError("行情包含空值或无穷值")
    if (d[["open","high","low","close"]]<=0).any().any() or (d.volume<0).any(): raise ValueError("价格/成交量异常")
    if (d.low>d[["open","close"]].min(axis=1)).any() or (d.high<d[["open","close"]].max(axis=1)).any():
        raise ValueError("OHLC关系异常")
    return d

def build_signals(d):
    c=d.close
    ma20=c.rolling(20,min_periods=20).mean()
    ma60=c.rolling(60,min_periods=60).mean()
    vol60=c.pct_change().rolling(60,min_periods=60).std()*np.sqrt(ANNUAL_DAYS)
    s=pd.DataFrame(index=d.index)
    votes=[]
    for a,b in PAIRS_V50:
        col=f"MA{a}_{b}"
        s[col]=(c.rolling(a,min_periods=a).mean()>c.rolling(b,min_periods=b).mean()).astype(float)
        s.loc[c.rolling(b,min_periods=b).count()<b,col]=np.nan
        votes.append(s[col])
    s["v50_votes"]=pd.concat(votes,axis=1).mean(axis=1)
    s["vol60"]=vol60
    s["V5_0_ensemble"]=s["v50_votes"]*(0.15/vol60).clip(upper=1.0)
    ma15=c.rolling(15,min_periods=15).mean()
    s["MA15_60"]=(ma15>ma60).astype(float)
    s.loc[ma60.isna(),"MA15_60"]=np.nan
    s["MA20_60"]=(ma20>ma60).astype(float)
    s["MA20_60_vol15"]=s["MA20_60"]*(0.15/vol60).clip(upper=1.0)
    s["buy_hold"]=1.0
    # Research candidate: partial entry on price above a rising MA20; full exposure after MA20>MA60.
    early=pd.Series(0.0,index=d.index)
    early.loc[(c>ma20)&(ma20>ma20.shift(5))]=0.5
    early.loc[(ma20>ma60)&(c>ma20)]=1.0
    early.loc[ma60.isna()]=np.nan
    s["early_reversal_half_full"]=early
    # Momentum confirmation candidate: require both positive 20d momentum and price above MA60.
    s["price_above_MA60_mom20"]=((c>ma60)&(c>c.shift(20))).astype(float)
    s.loc[ma60.isna(),"price_above_MA60_mom20"]=np.nan
    return s

def simulate(d,target,start=None,end=None,fee_rate=FEE_RATE,slippage=SLIPPAGE,
             band=REBALANCE_BAND,capital=CAPITAL,signal_delay=1,
             max_participation=0.01):
    dates=d.index
    mask=np.ones(len(d),dtype=bool)
    if start: mask &= dates>=pd.Timestamp(start)
    if end: mask &= dates<pd.Timestamp(end)
    idx=np.flatnonzero(mask)
    cash=float(capital); shares=0; total_cost=0.; total_fee=0.; total_slip=0.
    # Input CSV volume is normalized to 100-share lots. Use only prior sessions:
    # today's full-day volume is unavailable at the opening execution time.
    adv20_shares=d.volume.shift(1).rolling(20,min_periods=20).mean()*LOT_SIZE
    eq=[]; exposures=[]; fills=[]; blocked=0; volume_limited=0
    for i in idx:
        signal_i=i-signal_delay
        if signal_i<0: continue
        tgt=target.iloc[signal_i]
        if pd.isna(tgt) or not np.isfinite(float(tgt)): continue
        tgt=float(np.clip(tgt,0,1))
        bar=d.iloc[i]; px=float(bar.open)
        nav_open=cash+shares*px
        current_weight=shares*px/nav_open if nav_open>0 else 0.
        delta=0; fee=slip_cost=0.
        if abs(current_weight-tgt)>=band:
            desired=int((nav_open*tgt/px)//LOT_SIZE)*LOT_SIZE
            delta=desired-shares
            # Cap order size to 1% of trailing 20-session ADV, rounded to board lots.
            # This is a conservative capacity proxy, not a full order-book fill model.
            adv=float(adv20_shares.iloc[i]) if pd.notna(adv20_shares.iloc[i]) else 0.0
            cap_shares=int((adv*max_participation)//LOT_SIZE)*LOT_SIZE
            if delta and cap_shares<=0:
                delta=0; volume_limited+=1
            elif delta>cap_shares:
                delta=cap_shares; volume_limited+=1
            elif delta< -cap_shares:
                delta=-cap_shares; volume_limited+=1
            prev_close=float(d.close.iloc[i-1])
            up=math.floor(prev_close*1.10*1000+0.5)/1000
            down=math.floor(prev_close*0.90*1000+0.5)/1000
            # Conservative proxy only; no claim of exchange-level limit simulation.
            if delta and (float(bar.volume)<=0 or (delta>0 and px>=up-1e-9) or (delta<0 and px<=down+1e-9)):
                blocked+=1; delta=0
            if delta>0:
                delta=min(delta,max(0,int((cash-MIN_FEE)/(px*(1+fee_rate+slippage))//LOT_SIZE)*LOT_SIZE))
                while delta>0 and delta*px*(1+slippage)+max(MIN_FEE,delta*px*fee_rate)>cash:
                    delta-=LOT_SIZE
            if delta:
                fee=max(MIN_FEE,abs(delta)*px*fee_rate)
                slip_cost=abs(delta)*px*slippage
                cash-=delta*px+fee+slip_cost
                shares+=delta
                total_fee+=fee; total_slip+=slip_cost; total_cost+=fee+slip_cost
                fills.append({"date":dates[i].date().isoformat(),
                    "signal_date":dates[signal_i].date().isoformat(),
                    "side":"BUY" if delta>0 else "SELL",
                    "quantity_shares":delta,"quantity_lots":delta//LOT_SIZE,
                    "open_proxy":px,"commission":fee,"slippage_cost":slip_cost,
                    "target_weight":tgt,"cash_after":cash,"shares_after":shares})
        if cash < -1e-6 or shares<0 or shares%LOT_SIZE: raise RuntimeError("账户约束失败")
        nav_close=cash+shares*float(bar.close)
        eq.append((dates[i],nav_close))
        exposures.append(shares*float(bar.close)/nav_close if nav_close else 0.)
    equity=pd.Series(dict(eq),dtype=float).sort_index()
    trades=pd.DataFrame(fills,columns=["date","signal_date","side","quantity_shares","quantity_lots",
        "open_proxy","commission","slippage_cost","target_weight","cash_after","shares_after"])
    m=metrics(equity,trades,total_fee,total_slip,float(np.mean(exposures)) if exposures else 0.)
    m["blocked_orders"]=blocked
    m["volume_limited_orders"]=volume_limited
    if not equity.empty:
        vals=np.r_[CAPITAL,equity.to_numpy(float)]
        peaks=np.maximum.accumulate(vals)
        underwater=vals/peaks-1.0
        max_duration=0; current=0
        for x in underwater:
            if x < -1e-12:
                current+=1; max_duration=max(max_duration,current)
            else:
                current=0
        m["max_drawdown_duration_sessions"]=int(max_duration)
        daily=equity.pct_change().dropna()
        m["worst_daily_return"]=float(daily.min()) if not daily.empty else np.nan
        m["best_daily_return"]=float(daily.max()) if not daily.empty else np.nan
    return m,equity,trades

def metrics(equity,trades,fees,slippage_cost,avg_exposure):
    if equity.empty: return {}
    values=np.r_[CAPITAL,equity.to_numpy(float)]
    rets=values[1:]/values[:-1]-1
    years=max((equity.index[-1]-equity.index[0]).days/365.25,1/365.25)
    cagr=(values[-1]/values[0])**(1/years)-1 if values[-1]>0 else -1.
    sd=float(np.std(rets,ddof=1)) if len(rets)>1 else np.nan
    vol=sd*np.sqrt(ANNUAL_DAYS) if np.isfinite(sd) else np.nan
    sharpe=float(np.mean(rets)/sd*np.sqrt(ANNUAL_DAYS)) if len(rets)>1 and sd>0 else np.nan
    peak=np.maximum.accumulate(values)
    return {"start":equity.index[0].date().isoformat(),"end":equity.index[-1].date().isoformat(),
        "ending_equity":float(values[-1]),"total_return":float(values[-1]/CAPITAL-1),
        "cagr":float(cagr),"annual_volatility":float(vol),
        "max_drawdown":float(np.min(values/peak-1)),"sharpe_rf0":sharpe,
        "trade_count":int(len(trades)),"commission_total":float(fees),
        "slippage_total":float(slippage_cost),"total_cost":float(fees+slippage_cost),
        "average_exposure":float(avg_exposure)}

def annual_returns(equity):
    if equity.empty:return pd.DataFrame()
    rows=[]; prev=CAPITAL
    for year,g in equity.groupby(equity.index.year):
        end=float(g.iloc[-1]); rows.append({"year":year,"start_equity":prev,"end_equity":end,"return":end/prev-1})
        prev=end
    return pd.DataFrame(rows)

def run(args):
    d=load_bars(Path(args.csv)); sig=build_signals(d)
    out=Path(args.out); out.mkdir(parents=True,exist_ok=True)
    strategies={k:sig[k] for k in ["buy_hold","MA15_60","MA20_60","MA20_60_vol15","V5_0_ensemble",
                                   "early_reversal_half_full","price_above_MA60_mom20"]}
    periods=[("train","2015-01-01","2022-01-01"),
             ("validation","2022-01-01","2024-01-01"),
             ("historical_holdout_exploratory","2024-01-01",None),
             ("full","2015-01-01",None)]
    scenarios=[("base",FEE_RATE,SLIPPAGE,1),
               ("cost_stress",0.00030,0.00100,1),
               ("delay_2_sessions",FEE_RATE,SLIPPAGE,2),
               ("combined_stress",0.00030,0.00100,2)]
    rows=[]; curves={}
    for period,start,end in periods:
        for name,target in strategies.items():
            for scenario,fee,slip,delay in scenarios:
                m,e,t=simulate(d,target,start,end,fee,slip,signal_delay=delay)
                rows.append({"period":period,"strategy":name,"scenario":scenario,**m})
                if period in ("full","historical_holdout_exploratory") and scenario=="base":
                    curves[f"{period}_{name}"]=e
                    t.to_csv(out/f"trades_{period}_{name}.csv",index=False,encoding="utf-8-sig")
    metrics_df=pd.DataFrame(rows)
    metrics_df.to_csv(out/"strategy_metrics.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(curves).to_csv(out/"equity_curves.csv",index_label="date",encoding="utf-8-sig")
    # Annual returns from continuous full-period simulations, not separately reset yearly accounts.
    annual=[]
    for name,target in strategies.items():
        _,e,_=simulate(d,target,"2015-01-01",None)
        a=annual_returns(e); a.insert(0,"strategy",name); annual.append(a)
    pd.concat(annual,ignore_index=True).to_csv(out/"annual_returns.csv",index=False,encoding="utf-8-sig")
    # Parameter sensitivity is ranked on validation only; historical holdout is not used to choose parameters.
    grid=[]
    for short in [10,15,20,30,40,50]:
        for long in [40,60,80,100,120,150,200]:
            if long<=short: continue
            ma_s=d.close.rolling(short).mean(); ma_l=d.close.rolling(long).mean()
            target=(ma_s>ma_l).astype(float); target[ma_l.isna()]=np.nan
            mt,_,_=simulate(d,target,"2015-01-01","2022-01-01")
            mv,_,_=simulate(d,target,"2022-01-01","2024-01-01")
            grid.append({"short_ma":short,"long_ma":long,
                "train_cagr":mt.get("cagr"),"train_mdd":mt.get("max_drawdown"),"train_sharpe":mt.get("sharpe_rf0"),
                "validation_cagr":mv.get("cagr"),"validation_mdd":mv.get("max_drawdown"),
                "validation_sharpe":mv.get("sharpe_rf0"),"validation_trades":mv.get("trade_count")})
    grid_df=pd.DataFrame(grid).sort_values(["validation_sharpe","validation_mdd"],ascending=[False,False])
    grid_df.to_csv(out/"parameter_sensitivity.csv",index=False,encoding="utf-8-sig")
    # Reproducibility manifest and data checks.
    import hashlib
    csv_bytes=Path(args.csv).read_bytes()
    manifest={"csv_path":str(Path(args.csv).name),
              "csv_sha256":hashlib.sha256(csv_bytes).hexdigest(),
              "rows":int(len(d)),"first_date":str(d.index.min().date()),
              "last_date":str(d.index.max().date()),
              "duplicate_dates":int(d.index.duplicated().sum()),
              "volume_assumption":"local CSV stores 100-share lots; raw Tencent/Sina provider values are shares and are divided by 100; full-history Tencent cross-check pending",
              "execution":"previous close signal, next session open proxy",
              "max_participation":0.01,"adv_window":20}
    (out/"run_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    # Latest signal snapshot for research transparency.
    snap=sig.tail(15).copy(); snap.insert(0,"date",snap.index.date.astype(str))
    snap.to_csv(out/"signal_snapshot.csv",index=False,encoding="utf-8-sig")
    report=[]
    report.append("GoldTrend V5.2 Research v0.3")
    report.append(f"Data: {d.index.min().date()} to {d.index.max().date()}, n={len(d)}")
    report.append("Train 2015-2021; validation 2022-2023; historical holdout 2024-2026-12-08 (already inspected in prior research; exploratory, not blind).")
    report.append("New forward data from 2026-12-09 onward should be treated as prospective out-of-sample evidence.")
    report.append("Execution: close signal -> next session open proxy; costs base fee 1.5bp/min 5 CNY, slippage 2bp; 100-share lots; 5 percentage-point rebalance band; order cap 1% of prior 20-session ADV (no same-day volume look-ahead).")
    report.append("Stress: fee 3bp/min 5 CNY + slippage 10bp; delayed execution uses signal from two sessions earlier.")
    report.append("Sharpe assumes risk-free rate zero and uses sample standard deviation (ddof=1), annualized by sqrt(252).")
    report.append("Limitations: no order book/queue/market impact, no explicit distributions, no cash interest, simplified 10% price-limit proxy; ADV cap is a rough capacity proxy, not a fill guarantee. CSV volume is assumed to be 100-share lots and should be independently confirmed.")
    report.append("No connection to or modification of V5.0 paper.sqlite.")
    report.append("\nBase scenario train/validation/historical holdout:")
    view=metrics_df[(metrics_df.scenario=="base") & metrics_df.period.isin(["train","validation","historical_holdout_exploratory"])]
    report.append(view[["period","strategy","cagr","max_drawdown","sharpe_rf0","trade_count","total_cost","average_exposure"]].round(4).to_string(index=False))
    report.append("\nValidation and historical holdout cost/delay stress:")
    view2=metrics_df[(metrics_df.period.isin(["validation","historical_holdout_exploratory"])) & (metrics_df.strategy.isin(["V5_0_ensemble","MA15_60","MA20_60","MA20_60_vol15"]))]
    report.append(view2[["period","strategy","scenario","cagr","max_drawdown","sharpe_rf0","trade_count","total_cost","volume_limited_orders"]].round(4).to_string(index=False))
    report.append("\nTop validation parameter combinations:")
    report.append(grid_df.head(10).round(4).to_string(index=False))
    (out/"README_results.txt").write_text("\n".join(report),encoding="utf-8")
    print("行情区间:",d.index.min().date(),"至",d.index.max().date(),"样本数:",len(d))
    print("\n基础成本：训练集/验证集/历史探索性留出集")
    print(view[["period","strategy","cagr","max_drawdown","sharpe_rf0","trade_count","total_cost"]].round(4).to_string(index=False))
    print("\n成本/延迟压力测试：")
    print(view2[["period","strategy","scenario","cagr","max_drawdown","sharpe_rf0","trade_count","total_cost","volume_limited_orders"]].round(4).to_string(index=False))
    print("\n验证集参数敏感性前10名：")
    print(grid_df.head(10).round(4).to_string(index=False))
    print("\n结果目录:",out.resolve())

if __name__=="__main__":
    p=argparse.ArgumentParser(description="GoldTrend V5.2 独立量化研究")
    p.add_argument("--csv",default="518880_daily.csv")
    p.add_argument("--out",default="results_v52")
    run(p.parse_args())
