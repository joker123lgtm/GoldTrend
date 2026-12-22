"""M01 manual watchlist. Offline unless --collect YYYY-MM-DD is specified."""
import argparse
from datetime import date, datetime
import json
from collect_medical_20261219 import BASE, CN, ETF, STOCK, FUND, collect, stamp
from medical_data_20261219 import RECEIPTS, LAST, parse, load, screen, require, digest
from medical_20261219 import write


def explain(r):
    s = r["code"]
    reasons = []
    if r["price"] <= r["ma100"]:
        reasons.append("未站上100日均线")
    if r["return63"] <= 0:
        reasons.append("63日收益非正")
    if s not in FUND and r["min_amount20"] < 1e7:
        reasons.append("近20日最低成交额不足")
    if s in STOCK:
        if r["lot_value"] > 5000:
            reasons.append("一手超过5000元")
        if r["eligible"] and not r["screen_pass"] and r["lot_value"] <= 5000:
            reasons.append("无合格ETF")
    return "、".join(reasons) or ("初筛通过，待核实财务与公告" if s in STOCK else "初筛通过，待月末复核")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--collect", type=date.fromisoformat, metavar="YYYY-MM-DD",
                   help="Download public data after the requested trading day's NAVs are posted")
    args = p.parse_args()
    if args.collect:
        now = datetime.now(CN)
        last = args.collect.isoformat()
        require(last >= LAST and (args.collect < now.date() or
                (args.collect == now.date() and now.hour >= 15)), "invalid or unfinished session")
        source = collect(last)
        days, bars, audit = parse(source, last)
    else:
        source = RECEIPTS
        days, bars, audit = load()
    rows = []
    for r in screen(days, bars):
        s = r["code"]
        row = {"日期":days[-1], "类别":"ETF" if s in ETF else "股票" if s in STOCK else "场外基金",
               "代码":s, "名称":r["name"], "收盘或单位净值":r["price"], "100日均价":round(r["ma100"],6),
               "63日收益":format(r["return63"],".2%"), "20日最低成交额（元）":r["min_amount20"],
               "一手金额（元）":r["lot_value"], "研究预览":explain(r)}
        rows.append(row)
        print(s,r["name"],row["63日收益"],row["研究预览"])
    folder = BASE/"screens"/stamp()
    folder.mkdir(exist_ok=False, parents=True)
    write(folder/"watchlist.csv",rows)
    with (folder/"sources.json").open("x",encoding="utf8") as f:
        json.dump(dict(day=days[-1], receipt=source.name, manifest=digest(source/"manifest.json"),
                       audit=audit), f, indent=2)
    print(folder)


if __name__ == "__main__":
    main()
