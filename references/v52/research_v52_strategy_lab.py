# -*- coding: utf-8 -*-
"""GoldTrend V5.2 Strategy Lab: trend + staged pullback accumulation."""
import argparse, json, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import research_v52 as base

def add_candidates(d):
    c=d.close
    ma20=c.rolling(20).mean()
    ma50=c.rolling(50).mean()
    ma60=c.rolling(60).mean()
    ma120=c.rolling(120).mean()
    ma200=c.rolling(200).mean()
    vol20=c.pct_change().rolling(20).std()*np.sqrt(252)
    vol60=c.pct_change().rolling(60).std()*np.sqrt(252)
    high60=c.rolling(60).max()
    dd60=c/high60-1
    bull=((ma50>ma200)&(c>ma200)).astype(float)
    out=pd.DataFrame(index=d.index)
    base_sig=base.build_signals(d)
    out["V5_0_ensemble"]=base_sig["V5_0_ensemble"]
    out["MA20_60_vol15"]=base_sig["MA20_60_vol15"]
    votes=base_sig["v50_votes"]
    # Predeclared volatility target variants; test only in train/validation before considering any selection.
    for target_vol in [0.12,0.15,0.18,0.20]:
        out[f"V50_voltarget_{int(target_vol*100)}"]=(votes*(target_vol/vol60)).clip(upper=1.0)
    # Add a modest staged pullback sleeve on top of V5.0, only when the long-term regime is bullish.
    # This tests the user's "buy more on deeper pullbacks" idea without replacing the proven baseline.
    pullback_boost=(0.10*(dd60<=-0.03)+0.15*(dd60<=-0.06)+0.15*(dd60<=-0.09)).astype(float)
    out["V50_plus_ladder_boost"]=(base_sig["V5_0_ensemble"]+pullback_boost*bull).clip(0,1)
    # A stable strategic core (40%) plus three 20% tactical buy-the-dip tranches.
    for name,levels in [("ladder_3_6_9",(0.03,0.06,0.09)),
                        ("ladder_4_8_12",(0.04,0.08,0.12))]:
        extra=sum((dd60<=-x).astype(float)*0.20 for x in levels)
        out[name]=(0.40*bull+extra*bull).clip(0,1)
    # Same staged design, but reduce the whole exposure in high realized volatility.
    vol_scale=(0.18/vol20).clip(upper=1.0).fillna(0.0)
    out["ladder_3_6_9_volguard"]=out["ladder_3_6_9"]*vol_scale
    # Trend-strength sleeve: 30% core when long trend is positive; 70% voted trend sleeve.
    vote=base.build_signals(d)["v50_votes"].fillna(0)
    out["core_plus_vote"]=(0.30*bull+0.70*vote*(0.15/vol60).clip(upper=1.0)).clip(0,1)
    # A more conservative regime filter: core and tactical sleeve only when price above MA120 too.
    bull_strict=((ma50>ma200)&(c>ma120)&(ma20>ma60)).astype(float)
    out["ladder_strict_regime"]=(0.40*bull_strict+
        0.20*(dd60<=-0.03).astype(float)*bull_strict+
        0.20*(dd60<=-0.06).astype(float)*bull_strict+
        0.20*(dd60<=-0.09).astype(float)*bull_strict).clip(0,1)
    out.loc[ma200.isna(),:]=np.nan
    return out

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--csv",default="518880_daily.csv")
    ap.add_argument("--out",default="strategy_lab_v1")
    a=ap.parse_args()
    d=base.load_bars(Path(a.csv))
    targets=add_candidates(d)
    out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
    periods=[("train","2015-01-01","2022-01-01"),
             ("validation","2022-01-01","2024-01-01"),
             ("historical_holdout_exploratory","2024-01-01",None)]
    scenarios=[("base",base.FEE_RATE,base.SLIPPAGE,1),
               ("cost_stress",0.00030,0.00100,1),
               ("delay_2",base.FEE_RATE,base.SLIPPAGE,2),
               ("combined_stress",0.00030,0.00100,2)]
    rows=[]; curves={}
    for period,start,end in periods:
        for strategy in targets.columns:
            for scen,fee,slip,delay in scenarios:
                m,e,t=base.simulate(d,targets[strategy],start,end,fee_rate=fee,slippage=slip,signal_delay=delay)
                rows.append({"period":period,"strategy":strategy,"scenario":scen,**m})
                if scen=="base":
                    curves[f"{period}_{strategy}"]=e
                    t.to_csv(out/f"trades_{period}_{strategy}.csv",index=False,encoding="utf-8-sig")
    metrics=pd.DataFrame(rows)
    metrics.to_csv(out/"strategy_metrics.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(curves).to_csv(out/"equity_curves.csv",index_label="date",encoding="utf-8-sig")
    # A fixed, non-optimized ladder is the main hypothesis. Export signal exposures for inspection.
    snap=targets.tail(100).copy()
    snap.insert(0,"date",snap.index.date.astype(str))
    snap.to_csv(out/"target_weights_last100.csv",index=False,encoding="utf-8-sig")
    # Annual returns, continuous equity, only base cost.
    annual=[]
    for strategy in targets.columns:
        _,e,_=base.simulate(d,targets[strategy],"2015-01-01",None)
        ar=base.annual_returns(e); ar.insert(0,"strategy",strategy); annual.append(ar)
    pd.concat(annual,ignore_index=True).to_csv(out/"annual_returns.csv",index=False,encoding="utf-8-sig")
    manifest={"csv_sha256":hashlib.sha256(Path(a.csv).read_bytes()).hexdigest(),
              "rows":len(d),"start":str(d.index.min().date()),"end":str(d.index.max().date()),
              "execution":"close signal to next session open proxy",
              "base_fee":base.FEE_RATE,"minimum_fee":base.MIN_FEE,"slippage":base.SLIPPAGE,
              "lot_size":base.LOT_SIZE,"rebalance_band":base.REBALANCE_BAND,
              "ladder_logic":"40% core in bull regime MA50>MA200 and close>MA200; add 20% at 3/6/9% drawdown from rolling 60-session high; max 100%; no buying ladder in bear regime",
              "selection_rule":"use train and validation for research; 2024+ is exploratory holdout already viewed; do not tune to it"}
    (out/"run_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    print("DATA",d.index.min().date(),d.index.max().date(),len(d))
    view=metrics[(metrics.scenario=="base") & metrics.period.isin(["train","validation","historical_holdout_exploratory"])]
    cols=["period","strategy","cagr","max_drawdown","sharpe_rf0","trade_count","total_cost","average_exposure"]
    print("\nBASE RESULTS")
    print(view[cols].round(4).to_string(index=False))
    print("\nSTRESS RESULTS (validation + historical holdout)")
    stress=metrics[(metrics.scenario!="base") & metrics.period.isin(["validation","historical_holdout_exploratory"])]
    print(stress[["period","strategy","scenario","cagr","max_drawdown","sharpe_rf0","trade_count","total_cost"]].round(4).to_string(index=False))
    print("\nOUT",out.resolve())

if __name__=="__main__": main()
