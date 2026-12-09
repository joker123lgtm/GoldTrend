"""Normalize ETF snapshots and keep provider disagreements rather than filling gaps."""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from collect_cross_asset_sources import CN, FUNDS

OHLC = ["open", "high", "low", "close"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def tencent(root, code, lo, hi):
    market = FUNDS[code][0]
    rows = []
    for path in sorted((root / "raw/tencent" / code).glob("*.json")):
        value = read_json(path)["data"][market + code]
        if any(name in value for name in ("qfqday", "hfqday")):
            raise ValueError(f"Adjusted bars unexpectedly returned by {path}")
        rows.extend(value.get("day", []))
    table = pd.DataFrame([row[:6] for row in rows], columns=["date", "open", "close", "high", "low", "volume"])
    table["date"] = pd.to_datetime(table.date)
    table = table.loc[table.date.between(lo, hi), ["date", *OHLC, "volume"]].sort_values("date")
    if table.empty or table.date.duplicated().any():
        raise ValueError(f"Empty history or duplicated dates for {code}")
    table[OHLC + ["volume"]] = table[OHLC + ["volume"]].apply(pd.to_numeric)
    return table.set_index("date")


def sina(root, code):
    path = root / f"raw/sina/{code}.json"
    raw = pd.DataFrame(read_json(path)["result"]["data"])
    raw["date"] = pd.to_datetime(raw.pop("day"))
    return raw.set_index("date")[OHLC + ["volume"]].apply(pd.to_numeric).sort_index()


def yahoo(root, code):
    detail = read_json(root / f"raw/yahoo/{code}.json")["chart"]["result"][0]
    quote = pd.DataFrame(detail["indicators"]["quote"][0])
    index = [datetime.fromtimestamp(x, CN).date() for x in detail["timestamp"]]
    quote.index = pd.DatetimeIndex(index, name="date")
    adjusted = detail["indicators"].get("adjclose", [])
    quote["adjusted_close"] = adjusted[0]["adjclose"] if adjusted else np.nan
    events = []
    for kind, items in detail.get("events", {}).items():
        for item in items.values():
            events.append({
                "symbol": code, "provider": "Yahoo", "kind": kind,
                "effective_date": datetime.fromtimestamp(item["date"], CN).date().isoformat(),
                **{key: value for key, value in item.items() if key != "date"},
            })
    return quote, events


def nav(root, code):
    text = (root / f"raw/nav/{code}.js").read_text(encoding="utf-8-sig")
    unit_match = re.search(r"var Data_netWorthTrend\s*=\s*(\[[^;]*\]);", text)
    accumulated_match = re.search(r"var Data_ACWorthTrend\s*=\s*(\[[^;]*\]);", text)
    if unit_match is None:
        raise ValueError(f"Missing NAV for {code}")
    rows = [{
        "nav_date": datetime.fromtimestamp(item["x"] / 1000, CN).date().isoformat(),
        "unit_nav_cny": item["y"], "vendor_daily_pct": item.get("equityReturn"),
        "provider_event_text": item.get("unitMoney") or "",
    } for item in json.loads(unit_match.group(1))]
    frame = pd.DataFrame(rows).set_index("nav_date")
    if accumulated_match is not None:
        accumulated = {datetime.fromtimestamp(ts / 1000, CN).date().isoformat(): value
                       for ts, value in json.loads(accumulated_match.group(1))}
        frame["vendor_accumulated_nav"] = frame.index.map(accumulated)
    return frame


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(code, primary, other, source, out):
    ref = other.dropna(subset=OHLC + ["volume"])
    joined = primary.merge(ref, left_index=True, right_index=True, how="inner",
                           suffixes=("_tencent", "_secondary"))
    gap = pd.DataFrame({key: (joined[f"{key}_tencent"] - joined[f"{key}_secondary"]).abs() for key in OHLC})
    share_gap = (joined.volume_tencent * 100 - joined.volume_secondary).abs()
    price_ok = gap.le(0.00051).all(axis=1)
    volume_ok = share_gap.le(50)
    error = joined.loc[~(price_ok & volume_ok)].copy()
    error["price_max_abs_gap_cny"] = gap.max(axis=1)
    error["volume_shares_gap"] = share_gap
    error.to_csv(out / f"{code}_{source}_differences.csv", index_label="date")
    return {
        "symbol": code, "secondary": source, "overlap_sessions": len(joined),
        "all_ohlc_match_within_half_tick": int(price_ok.sum()),
        "volume_match_within_50_shares": int(volume_ok.sum()),
        "different_ohlc_sessions": int((~price_ok).sum()),
        "different_volume_sessions": int((~volume_ok).sum()),
        "max_price_gap_cny": gap.max().max(),
        "overlap_start": joined.index.min().date().isoformat(),
        "overlap_end": joined.index.max().date().isoformat(),
    }


def audit(root, gold):
    out = root / "data"
    out.mkdir(exist_ok=False)
    diff = root / "quality"
    diff.mkdir(exist_ok=False)
    scope = read_json(root / "collection_scope.json")
    lo, hi = pd.Timestamp(scope["date_start"]), pd.Timestamp(scope["date_end"])
    local = pd.read_csv(gold, parse_dates=["date"]).set_index("date")
    reference_dates = local.index.unique().sort_values()
    statuses, comparisons, acts, missing, moves = [], [], [], [], []
    for code in FUNDS:
        primary = tencent(root, code, lo, hi)
        fill_dates = reference_dates[(reference_dates >= primary.index.min()) & (reference_dates <= primary.index.max())]
        skipped = fill_dates.difference(primary.index)
        unexpected = primary.index.difference(fill_dates)
        missing.extend({"symbol": code, "date": x.date().isoformat(), "type": "missing_vs_local_gold_calendar"}
                       for x in skipped)
        missing.extend({"symbol": code, "date": x.date().isoformat(), "type": "not_in_local_gold_calendar"}
                       for x in unexpected)
        values = primary[OHLC + ["volume"]]
        if not np.isfinite(values).all().all() or (primary[OHLC] <= 0).any().any() or (primary.volume < 0).any():
            raise ValueError(f"Invalid prices or volume in {code}")
        invalid = (primary.low.gt(primary[["open", "close"]].min(axis=1))
                   | primary.high.lt(primary[["open", "close"]].max(axis=1))
                   | primary.low.gt(primary.high)).sum()
        if invalid:
            raise ValueError(f"Invalid OHLC relationships in {code}")
        filename = out / f"{code}_daily_unadjusted.csv"
        primary.to_csv(filename, index_label="date")
        close_returns = primary.close.pct_change()
        moves.extend({"symbol": code, "date": x.date().isoformat(), "unadjusted_close_change": change}
                     for x, change in close_returns.loc[close_returns.abs().ge(.10)].items())

        comparisons.append(compare(code, primary, sina(root, code), "sina", diff))
        vendor, events = yahoo(root, code)
        vendor.to_csv(out / f"{code}_yahoo_reference.csv", index_label="date")
        comparisons.append(compare(code, primary, vendor, "yahoo", diff))
        acts.extend(events)
        n = nav(root, code)
        n.to_csv(out / f"{code}_nav_reference.csv", index_label="nav_date", encoding="utf-8-sig")
        acts.extend({"symbol": code, "provider": "Eastmoney NAV", "kind": "NAV annotation",
                     "effective_date": nav_date, "provider_note": note}
                    for nav_date, note in n.provider_event_text.items() if note)
        statuses.append({
            "symbol": code, "rows": len(primary), "first_date": primary.index.min().date().isoformat(),
            "last_date": primary.index.max().date().isoformat(), "target_cutoff_complete": primary.index[-1] == hi,
            "missing_vs_local_gold_calendar": len(skipped), "zero_volume": int(primary.volume.eq(0).sum()),
            "raw_close_moves_at_least_10pct": int(close_returns.abs().ge(.10).sum()),
            "nav_first_date": n.index.min(), "nav_last_date": n.index.max(), "csv_sha256": digest(filename),
        })

    for name, rows, headers in (
        ("summary", statuses, None), ("crosscheck", comparisons, None),
        ("date_gaps", missing, ["symbol", "date", "type"]),
        ("large_unadjusted_moves", moves, ["symbol", "date", "unadjusted_close_change"]),
        ("vendor_event_candidates", acts, None),
    ):
        pd.DataFrame(rows, columns=headers).to_csv(diff / f"{name}.csv", index=False, encoding="utf-8-sig")
    fresh_gold = tencent(root, "518880", lo, hi)
    old = local.rename(columns={"volume": "volume_in_shares"})[OHLC + ["volume_in_shares"]].copy()
    old["volume"] = old.pop("volume_in_shares") * 100
    pd.DataFrame([compare("518880", fresh_gold, old, "frozen_local_scaled_to_shares", diff)]
                 ).to_csv(diff / "gold_vs_frozen.csv", index=False, encoding="utf-8-sig")
    print(pd.DataFrame(statuses).drop(columns="csv_sha256").to_string(index=False))
    print(pd.DataFrame(comparisons).to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    args = parser.parse_args()
    audit(args.root, args.gold)
