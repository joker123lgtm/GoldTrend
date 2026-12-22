"""Run M02 in a fresh output folder. --collect only builds a dated research preview."""
import argparse
from datetime import date, datetime
from itertools import combinations
import json
from statistics import mean
import numpy as np

from collect_medical_20261219 import CN, collect, stamp
from medical_data_20261219 import BASE, CAPITAL, START, END, LAST, MANIFEST, RECEIPTS, digest, parse, require
from medical_group_20261219 import RULES, PAIRS, PIN, frozen, features, select, replay, enrich
import medical_20261219 as m01
from medical_view_20261219 import view


def analyze(nav, days, journal, events):
    pnl = {s:sum(j["pnl"] for j in journal if j["pnl_code"]==s)
           for s in sorted(set(j["pnl_code"] for j in journal)-{""})}
    require(abs(sum(pnl.values())-nav[-1]+CAPITAL)<1e-5,"attribution")
    return dict(m01.stats(nav,days),cost=sum(t["fee"] for t in events),
                reserve=sum(j["reserve"] for j in journal), trades=sum(t["filled"] for t in events),
                failed=sum(not t["filled"] for t in events), attribution=pnl,
                avg_weight=mean(j["invested"] for j in journal))


def pairs(paths, metrics, window):
    n = len(window)-1
    years = m01.elapsed(window[0],window[-1])/365.2425
    starts = np.random.default_rng(20261219).integers(n,size=(5000,(n+62)//63))
    lengths = np.minimum(63,n-63*np.arange(starts.shape[1]))
    samples, logs, out = {}, {}, {}
    for k,nav in paths.items():
        r = logs[k] = np.diff(np.log(nav))
        prefix = np.r_[0.,np.cumsum(np.tile(r,2))]
        samples[k] = np.expm1((prefix[starts+lengths]-prefix[starts]).sum(axis=1)/years)
    for a,b in PAIRS:
        x,y = metrics["normal"][a],metrics["normal"][b]
        alpha = .025/len(PAIRS)
        lo,hi = np.quantile(samples[a]-samples[b],[alpha,1-alpha]).tolist()
        diff = {c:m[a]["cagr"]-m[b]["cagr"] for c,m in metrics.items() if a in m}
        wins = sum(u>v for u,v in zip(x["segments"],y["segments"]))
        k = int(np.argmax(np.convolve(logs[a]-logs[b],np.ones(63),"valid")))
        def outside(s):
            r = logs[s]
            return float(np.expm1(r.sum()-r[k:k+63].sum()))
        checks = dict(positive=x["cagr"]>0, gain=diff["normal"]>=.005,
                      risk=x["max_drawdown"]>=max(y["max_drawdown"],-.1),
                      duration=x["underwater_sessions"]<=y["underwater_sessions"],
                      costs=diff["expensive"]>0, tick=diff.get("tick",0)>=0,
                      segments=wins>=3, interval=lo>0)
        out[a+"-"+b] = dict(delta=diff,ci=[lo,hi],wins=wins,passed=all(checks.values()),
                           failed=[name for name,v in checks.items() if not v],
                           removed=[window[k+1],window[k+63]],remaining_return_delta=outside(a)-outside(b))
    return out


def overlap(paths, holdings):
    rows = []
    for a,b in combinations(paths,2):
        both = [(x,y) for x,y in zip(holdings[a],holdings[b]) if x or y]
        r,s = [np.diff(nav)/nav[:-1] for nav in (paths[a],paths[b])]
        rows.append(dict(left=a,right=b,active_union=len(both),
                         same_asset_share=sum(x==y for x,y in both)/len(both) if both else None,
                         correlation=float(np.corrcoef(r,s)[0,1]) if r.std() and s.std() else None))
    return rows


def preview(days,bars,out):
    f = features(days,bars,len(days)-1)
    m01.write(out/"features.csv",list(f.values()))
    rows = []
    for rule,name in RULES.items():
        code,w = select(rule,f)
        rows.append(dict(日期=days[-1],研究规则=rule,名称=name,空仓起步候选=code or "现金",
                         建仓目标=f"{w:.2%}",说明="月末复核，已有合格持仓优先保留" if rule=="L" else "月末复核"))
    m01.write(out/"preview.csv",rows)


def validate_old(rule,case,days,bars,nav,events):
    old,_,trades,_ = m01.replay(rule,days,bars,case=="expensive")
    require(np.array_equal(nav,old) and len(events)==len(trades),rule)
    for t,u in zip(events,trades):
        require(all(t[k]==u[k] for k in u), (rule,t["day"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect",type=date.fromisoformat)
    args = parser.parse_args()
    if args.collect:
        now = datetime.now(CN)
        last = args.collect.isoformat()
        require(last>=LAST and (args.collect<now.date() or
                (args.collect==now.date() and now.hour>=15)), "unfinished session")
        folder = collect(last)
        days,bars,audit = parse(folder,last)
        audit["stock_check"] = enrich(days,bars,folder)
        out = BASE/"group_screens"/stamp()
        out.mkdir(parents=True,exist_ok=False)
        summary = dict(source=folder.name,manifest=digest(folder/"manifest.json"),audit=audit)
    else:
        days,bars,inputs,audit = frozen()
        window = days[days.index(START):days.index(END)+1]
        out = BASE/"group_runs"/stamp()
        out.mkdir(parents=True,exist_ok=False)
        metrics, paths, holdings, table = {}, {}, {}, []
        m01.write(out/"monthly_features.csv",[row for f in inputs.values() for row in f.values()])
        for case in ("normal","expensive","tick"):
            m = metrics[case] = {}
            if case!="tick":
                ref,cost,n = m01.benchmark(case,window)
                m["B"] = dict(m01.stats(ref,window),cost=cost,trades=n)
            for rule,name in RULES.items():
                if case=="tick" and rule in ("F","L"):
                    continue
                nav,journal,events,plans = replay(rule,days,bars,inputs,case)
                if rule in ("P","S","M","F") and case!="tick":
                    validate_old(rule,case,days,bars,nav,events)
                for kind,rows in (("daily",journal),("orders",events),("signals",plans)):
                    if rows:
                        m01.write(out/f"{case}_{rule}_{kind}.csv",rows)
                s = m[rule] = analyze(nav,window,journal,events)
                if case=="normal":
                    paths[rule] = nav
                    holdings[rule] = [j["code"] for j in journal]
                table.append(dict(情景=case,策略=rule,名称=name,扣费年化=f'{s["cagr"]:.4%}',
                                  最大回撤=f'{s["max_drawdown"]:.4%}',最长水下交易日=s["underwater_sessions"],
                                  期末未恢复天数=s["open_underwater"],平均持仓=f'{s["avg_weight"]:.3%}',
                                  成交=s["trades"],未成交=s["failed"],交易费用=round(s["cost"],2),
                                  股息税预留=round(s["reserve"],2),期末权益=round(s["ending"],2)))
        m01.write(out/"comparison.csv",table)
        m01.write(out/"overlap.csv",overlap(paths,holdings))
        summary = dict(protocol=PIN,source=RECEIPTS.name,manifest=MANIFEST,audit=audit,
                       metrics=metrics,pairs=pairs(paths,metrics,window))
    preview(days,bars,out)
    with (out/"summary.json").open("x",encoding="utf8") as f:
        json.dump(summary,f,ensure_ascii=False,indent=2,allow_nan=False)
    if not args.collect:
        view(out)
    print(out)


if __name__=="__main__":
    main()
