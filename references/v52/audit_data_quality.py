# -*- coding: utf-8 -*-
"""GoldTrend V5.2 data-quality audit. Read-only; never modifies trading data or paper account."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
import numpy as np
import pandas as pd

REQUIRED = ["date", "open", "high", "low", "close", "volume"]

def load_local(path: Path) -> pd.DataFrame:
    d = pd.read_csv(path, parse_dates=["date"])
    missing = [c for c in REQUIRED if c not in d.columns]
    if missing:
        raise ValueError(f"CSV missing columns: {missing}")
    d = d[REQUIRED].copy().sort_values("date").set_index("date")
    for c in REQUIRED[1:]:
        d[c] = pd.to_numeric(d[c], errors="raise")
    return d

def structural_checks(d: pd.DataFrame) -> dict:
    price = d[["open", "high", "low", "close"]]
    returns = d.close.pct_change()
    ranges = (d.high - d.low) / d.close
    gaps = d.index.to_series().diff().dt.days
    checks = {
        "rows": int(len(d)),
        "start_date": str(d.index.min().date()),
        "end_date": str(d.index.max().date()),
        "duplicate_dates": int(d.index.duplicated().sum()),
        "missing_values": int(d.isna().sum().sum()),
        "nonpositive_prices": int((price <= 0).any(axis=1).sum()),
        "negative_volume_rows": int((d.volume < 0).sum()),
        "zero_volume_rows": int((d.volume == 0).sum()),
        "low_above_open_or_close": int((d.low > d[["open", "close"]].min(axis=1)).sum()),
        "high_below_open_or_close": int((d.high < d[["open", "close"]].max(axis=1)).sum()),
        "abs_close_return_gt_5pct": int((returns.abs() > .05).sum()),
        "abs_close_return_gt_8pct": int((returns.abs() > .08).sum()),
        "max_abs_close_return": float(returns.abs().max()),
        "max_intraday_range_pct": float(ranges.max()),
        "max_intraday_range_date": str(ranges.idxmax().date()),
        "calendar_gaps_gt_4_days": int((gaps > 4).sum()),
    }
    return checks

def run_tencent_check(local: pd.DataFrame, start: str, end: str):
    import akshare as ak
    # AkShare's Tencent ETF history endpoint was verified by the user for sh518880.
    raw = ak.stock_zh_a_hist_tx(symbol="sh518880", start_date=start.replace("-", ""),
                                end_date=end.replace("-", ""), adjust="")
    if raw is None or raw.empty:
        raise RuntimeError("Tencent endpoint returned no data")
    rename = {"date":"date", "open":"open", "high":"high", "low":"low", "close":"close", "volume":"volume"}
    t = raw.rename(columns=rename).copy()
    t["date"] = pd.to_datetime(t["date"])
    for c in ["open", "high", "low", "close", "volume"]:
        t[c] = pd.to_numeric(t[c], errors="raise")
    t = t.set_index("date").sort_index()
    # Tencent raw volume is shares; local project cache stores 100-share lots.
    t["volume_lots"] = t["volume"] / 100.0
    common = local.index.intersection(t.index)
    if len(common) == 0:
        raise RuntimeError("No overlapping dates between local CSV and Tencent data")
    rows = []
    for date in common:
        row = {"date": date.date().isoformat()}
        for col in ["open", "high", "low", "close"]:
            a, b = float(local.loc[date, col]), float(t.loc[date, col])
            row[f"{col}_local"] = a
            row[f"{col}_tencent"] = b
            row[f"{col}_abs_diff"] = abs(a-b)
        a, b = float(local.loc[date, "volume"]), float(t.loc[date, "volume_lots"])
        row["volume_local_lots"] = a
        row["volume_tencent_shares_div100"] = b
        row["volume_abs_diff_lots"] = abs(a-b)
        rows.append(row)
    comp = pd.DataFrame(rows)
    summary = {
        "tencent_rows": int(len(t)),
        "overlap_rows": int(len(comp)),
        "ohlc_exact_match_rows": int((comp[[f"{c}_abs_diff" for c in ["open","high","low","close"]]].max(axis=1) < 1e-9).sum()),
        "volume_exact_match_rows": int((comp.volume_abs_diff_lots < 0.51).sum()),
        "max_ohlc_abs_diff": float(comp[[f"{c}_abs_diff" for c in ["open","high","low","close"]]].to_numpy().max()),
        "max_volume_diff_lots": float(comp.volume_abs_diff_lots.max()),
        "tencent_start": str(t.index.min().date()),
        "tencent_end": str(t.index.max().date()),
    }
    return summary, comp

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="518880_daily.csv")
    ap.add_argument("--out", default="data_audit")
    ap.add_argument("--online", action="store_true", help="also fetch Tencent history and compare overlapping OHLCV")
    args = ap.parse_args()
    path = Path(args.csv)
    d = load_local(path)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    checks = structural_checks(d)
    ret = d.close.pct_change()
    suspicious = d.loc[ret.abs() > .05, ["open","high","low","close","volume"]].copy()
    suspicious.insert(0, "close_return", ret.loc[suspicious.index])
    suspicious.to_csv(out/"large_daily_moves.csv", encoding="utf-8-sig")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"csv": path.name, "sha256": digest, **checks,
                "volume_unit_assumption": "local CSV stores 100-share lots; Tencent raw volume / 100 is expected to match",
                "important": "large returns and calendar gaps are review flags, not automatic errors"}
    source_summary = None
    if args.online:
        source_summary, comp = run_tencent_check(d, checks["start_date"], checks["end_date"])
        comp.to_csv(out/"tencent_overlap.csv", index=False, encoding="utf-8-sig")
        manifest["tencent_crosscheck"] = source_summary
    (out/"audit.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 518880 行情数据质量审计", "", f"数据文件：`{path.name}`", f"SHA256：`{digest}`", "",
             "## 结构检查", ""]
    for k,v in checks.items(): lines.append(f"- {k}: {v}")
    lines += ["", "## 需要解释但不自动判错的项目", "",
              f"- 收盘价单日绝对涨跌超过5%的记录：{checks['abs_close_return_gt_5pct']}条，超过8%的记录：{checks['abs_close_return_gt_8pct']}条。详见 `large_daily_moves.csv`。",
              f"- 最大日内振幅：{checks['max_intraday_range_pct']:.2%}，日期 {checks['max_intraday_range_date']}。需结合当日行情/交易制度核验，不能仅凭幅度判为坏数据。",
              f"- 日历间隔超过4天：{checks['calendar_gaps_gt_4_days']}处，多数可能是周末或法定节假日；需与交易日历对照。",
              "- 本CSV没有成交额字段，单靠本地文件不能独立证明成交量单位；需通过腾讯原始成交量/100与本地手数逐日交叉验证。",
              "", "## 腾讯交叉验证", ""]
    if source_summary:
        for k,v in source_summary.items(): lines.append(f"- {k}: {v}")
    else:
        lines.append("尚未执行。运行时加 `--online` 获取腾讯历史数据并交叉验证重叠日期。")
    lines += ["", "## 解释", "",
              "华安基金官方产品页记录：基金成立日为2013-07-18，2013-07-24发生份额折算；本地行情从2013-07-29开始，因此该次折算发生在本地样本开始之前。基金分红/折算记录需以官方公告持续复核。",
              "", "## 研究结论边界", "",
              "结构检查通过不等于行情全部真实。只有在逐日独立数据源交叉验证、交易日历核对、公司行为核对完成后，才可把数据标记为高置信度。", ""]
    (out/"DATA_QUALITY_REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    print("结构审计完成：", out.resolve())
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    if source_summary: print("腾讯交叉验证：", json.dumps(source_summary, ensure_ascii=False))

if __name__ == "__main__": main()
