"""M01 public data only. Append-only captures, never access any portfolio."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode
import json
import time

CN = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "local_audit" / "medical"
ETF = {"512010": "易方达沪深300医药卫生", "512170": "华宝中证医疗", "515120": "广发中证创新药产业"}
STOCK = {"600276": "恒瑞医药", "600436": "片仔癀", "603259": "药明康德"}
FUND = {"110023": "易方达医疗保健行业混合A", "001717": "工银前沿医疗股票A"}


def jobs(last="2026-12-18"):
    year_end = int(last[:4])
    for s in ETF | STOCK:
        params = dict(secid="1."+s, klt=101, fqt=0, beg="20210101", end=last.replace("-", ""),
                      lmt=max(2500, 260*(year_end-2020)), fields1="f1,f2,f3,f4,f5,f6",
                      fields2="f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61")
        yield "em"+s, "https://push2his.eastmoney.com/api/qt/stock/kline/get?"+urlencode(params)
        yield "sina"+s, ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                         f"CN_MarketData.getKLineData?symbol=sh{s}&scale=240&ma=no&datalen=1023")
        if s in STOCK:
            yield "adj"+s, ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
                            f"sh{s},day,{year_end-1}-{last[5:7]}-01,{last},350,qfq")
            yield "div"+s, f"https://money.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus/stockid/{s}.phtml"
    for s in ETF | FUND:
        yield "dist"+s, f"https://fundf10.eastmoney.com/fhsp_{s}.html"
    for s in FUND:
        yield "nav"+s, f"https://fund.eastmoney.com/pingzhongdata/{s}.js"
        yield "fee"+s, f"https://fundf10.eastmoney.com/jjfl_{s}.html"
    for year in range(2021, year_end+1):
        for s in ETF:
            end = f"{year}-12-31" if year < year_end else last
            yield f"qq{year}_{s}", ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
                                    f"sh{s},day,{year}-01-01,{end},350,")


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def fetch(folder, job):
    name, url = job
    record = dict(url=url, key=name)
    for retry in range(2):
        time.sleep(.45+retry)
        try:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=12) as response:
                body = response.read(5000000)
                record.update(received=datetime.now(CN).isoformat(), status=response.status,
                              size=len(body), sha256=sha256(body).hexdigest())
            break
        except OSError as exc:
            record["last_error"] = str(exc)[:180]
    if "size" in record:
        with (folder/(name+".raw")).open("xb") as f:
            f.write(body)
    print(name, record.get("size", record.get("last_error")), flush=True)
    return record


def collect(last):
    folder = BASE/"receipts"/stamp()
    folder.mkdir(exist_ok=False, parents=True)
    print(folder, flush=True)
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(lambda job: fetch(folder, job), jobs(last)))
    with (folder/"manifest.json").open("x", encoding="utf8") as f:
        json.dump(rows, f, indent=2)
    if not any(r.get("size") for r in rows):
        raise SystemExit(1)
    return folder


if __name__ == "__main__":
    collect("2026-12-18")
