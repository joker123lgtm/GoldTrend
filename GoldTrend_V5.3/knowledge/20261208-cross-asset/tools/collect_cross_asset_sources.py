"""Collect public ETF data and primary research documents without changing project inputs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

START = date(2013, 7, 29)
CN = timezone(timedelta(hours=8))
FUNDS = {"518880": ("sh", ".SS"), "159934": ("sz", ".SZ"),
         "510300": ("sh", ".SS"), "513100": ("sh", ".SS")}
DOCUMENTS = {
    "papers/moskowitz-ooi-pedersen-2012.pdf":
        "https://research-api.cbs.dk/ws/portalfiles/portal/58851003/time_series_momentum_lasse_heje.pdf",
    "papers/hurst-ooi-pedersen-2017.pdf":
        "https://www.aqr.com/-/media/AQR/Documents/Insights/Journal-Article/AQR-JPM-Fall-2017.pdf",
    "papers/moreira-muir-NBER-w22208.pdf":
        "https://www.nber.org/system/files/working_papers/w22208/w22208.pdf",
    "papers/bailey-et-al-pbo.pdf":
        "https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf",
    "products/518880-product-summary-20260317.pdf":
        "https://www.huaan.com.cn/upload2010/2026/03/17/001306125_63166fc3-c425-334c-a857-f4cd187a7cea.pdf",
    "products/510300-product-summary-20261124.pdf":
        "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-11-24/510300_20261124_2XJH.pdf",
    "products/513100-split-result-20220114.pdf":
        "https://st.gtfund.com/report/2022/01/%E5%9B%BD%E6%B3%B0%E5%9F%BA%E9%87%91%E7%AE%A1%E7%90%86%E6%9C%89%E9%99%90%E5%85%AC%E5%8F%B8%E5%85%B3%E4%BA%8E%E7%BA%B3%E6%96%AF%E8%BE%BE%E5%85%8B100%E4%BA%A4%E6%98%93%E5%9E%8B%E5%BC%80%E6%94%BE%E5%BC%8F%E6%8C%87%E6%95%B0%E8%AF%81%E5%88%B8%E6%8A%95%E8%B5%84%E5%9F%BA%E9%87%91%E5%9F%BA%E9%87%91%E4%BB%BD%E9%A2%9D%E6%8B%86%E5%88%86%E7%BB%93%E6%9E%9C%E5%8F%8A%E6%81%A2%E5%A4%8D%E4%BA%A4%E6%98%93%E5%92%8C%E7%94%B3%E8%B4%AD%E3%80%81%E8%B5%8E%E5%9B%9E%E7%9A%84%E5%85%AC%E5%91%8A.pdf",
    "products/159934-consolidation-result-20250922.pdf":
        "https://cdn.efunds.com.cn/owch/data/bulletin/20250922/%E6%98%93%E6%96%B9%E8%BE%BE%E5%9F%BA%E9%87%91%E7%AE%A1%E7%90%86%E6%9C%89%E9%99%90%E5%85%AC%E5%8F%B8%E5%85%B3%E4%BA%8E%E6%98%93%E6%96%B9%E8%BE%BE%E9%BB%84%E9%87%91%E4%BA%A4%E6%98%93%E5%9E%8B%E5%BC%80%E6%94%BE%E5%BC%8F%E8%AF%81%E5%88%B8%E6%8A%95%E8%B5%84%E5%9F%BA%E9%87%91%E5%9F%BA%E9%87%91%E4%BB%BD%E9%A2%9D%E5%90%88%E5%B9%B6%E7%BB%93%E6%9E%9C%E7%9A%84%E5%85%AC%E5%91%8A.pdf?from=person",
    "products/510300-dividend-20260112.pdf":
        "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-01-12/510300_20260112_VTCZ.pdf",
    "products/513100-product-summary-20221111.pdf":
        "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2022-11-11/513100_20221111_GFTW.pdf",
    "papers/asness-moskowitz-pedersen-value-momentum.pdf":
        "https://w4.stern.nyu.edu/facdir/lpederse/papers/ValMomEverywhere.pdf",
    "papers/lettau-madhavan-NBER-w24250.pdf":
        "https://www.nber.org/system/files/working_papers/w24250/w24250.pdf",
}


def end_epoch(value):
    return int(datetime.combine(value, datetime.min.time(), tzinfo=CN).timestamp())


def jobs(end):
    for code, (market, suffix) in FUNDS.items():
        symbol = market + code
        for year in range(START.year, end.year + 1):
            lo = max(START, date(year, 1, 1))
            hi = min(end, date(year, 12, 31))
            params = f"{symbol},day,{lo},{hi},350,"
            yield (f"raw/tencent/{code}/{year}.json",
                   "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?" + urllib.parse.urlencode({"param": params}),
                   "tencent", code)
        yahoo_query = urllib.parse.urlencode({
            "interval": "1d", "period1": end_epoch(START), "period2": end_epoch(end + timedelta(days=1)),
            "events": "div,splits,capitalGains", "includeAdjustedClose": "true",
        })
        yield (f"raw/yahoo/{code}.json", f"https://query1.finance.yahoo.com/v8/finance/chart/{code}{suffix}?{yahoo_query}",
               "yahoo", code)
        yield (f"raw/sina/{code}.json",
               "https://quotes.sina.cn/cn/api/openapi.php/CN_MarketDataService.getKLineData"
               f"?symbol={symbol}&scale=240&ma=no&datalen=1023", "sina", code)
        yield (f"raw/nav/{code}.js", f"https://fund.eastmoney.com/pingzhongdata/{code}.js", "nav", code)
    symbols = ",".join(market + code for code, (market, _) in FUNDS.items())
    yield "raw/tencent/latest_quote.txt", f"https://qt.gtimg.cn/q={symbols}", "quote", None
    yield ("reference/usdcny_fred_dexchus.csv",
           f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXCHUS&cosd={START}&coed={end}",
           "fred", None)
    for path, url in DOCUMENTS.items():
        yield path, url, "pdf", None


def fetch(task, root):
    file, url, kind, code = task
    record = {"path": file, "source": url, "kind": kind, "symbol": code}
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "*/*", "Accept-Encoding": "identity"}
    if kind == "sina":
        headers["Referer"] = "https://finance.sina.com.cn/"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=18) as response:
                body = response.read(18_000_001)
                if not 0 < len(body) <= 18_000_000:
                    raise ValueError("Empty or oversized response")
                if kind == "pdf" and not body.startswith(b"%PDF-"):
                    raise ValueError("Response is not a PDF")
                if kind in {"tencent", "sina", "yahoo"}:
                    data = json.loads(body)
                    if kind == "tencent" and (data.get("code") != 0 or not data.get("data")):
                        raise ValueError("Invalid Tencent response")
                    if kind == "yahoo" and not data.get("chart", {}).get("result"):
                        raise ValueError("Invalid Yahoo response")
                    if kind == "sina" and not data.get("result", {}).get("data"):
                        raise ValueError("Invalid Sina response")
                if kind == "nav" and b"Data_netWorthTrend" not in body:
                    raise ValueError("Response does not include NAV history")
                if kind == "fred" and b"DEXCHUS" not in body.splitlines()[0]:
                    raise ValueError("Response does not include the requested FX series")
                path = root / file
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as file_handle:
                    file_handle.write(body)
                return {**record, "status": "saved", "bytes": len(body),
                        "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                        "sha256": hashlib.sha256(body).hexdigest(), "error": ""}
        except (OSError, ValueError) as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            if attempt < 2:
                time.sleep(0.7 * (attempt + 1))
    return {**record, "status": "failed"}


def collect(out, end):
    out.mkdir(parents=True, exist_ok=False)
    (out / "collection_scope.json").write_text(json.dumps({
        "date_start": START.isoformat(), "date_end": end.isoformat(), "funds": list(FUNDS),
        "prices": "Mainland traded ETF bar, unadjusted Tencent day series. Cross-check secondary raw histories.",
    }, indent=2) + "\n", encoding="utf-8")
    results = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        for result in executor.map(lambda task: fetch(task, out), jobs(end)):
            results.append(result)
            if result["status"] != "saved":
                print(result["path"], result["error"], flush=True)
    pd.DataFrame(results).to_csv(out / "source_manifest.csv", index=False, encoding="utf-8-sig")
    print(pd.DataFrame(results).groupby(["kind", "status"]).size().to_string(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    collect(args.out, args.end)
