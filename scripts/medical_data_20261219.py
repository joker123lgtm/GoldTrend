"""M01 offline inputs and product-level signals. No trading or database access."""
from datetime import datetime
from hashlib import sha256
import json
import re
from statistics import mean
from collect_medical_20261219 import CN, ROOT, BASE, ETF, STOCK, FUND, jobs

CAPITAL = 100000
START, END, LAST = "2021-12-10", "2026-12-11", "2026-12-18"
RECEIPTS = BASE/"receipts"/"20261218T164656917605Z"
PLAN = ROOT/"docs/v70/GoldTrend_V7.0_医药策略登记_20261219.md"
PLAN_HASH = "7677adf363409ed90bca38e8bdea3f7dd19fcca7383948941c7b62d7d4938c30"
MANIFEST = "ecc504fcc55dd09cb2f7c7fb2e62997dd80e98658b6c98593fbea53aa1dd5596"


def require(test, detail):
    if not test:
        raise ValueError(detail)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load():
    require(digest(PLAN) == PLAN_HASH, "protocol changed")
    manifest = RECEIPTS/"manifest.json"
    require(digest(manifest) == MANIFEST, "manifest changed")
    return parse(RECEIPTS, LAST)


def parse(folder, last):
    manifest = folder/"manifest.json"
    expected_urls = dict(jobs(last))
    raw = {}
    for r in json.loads(manifest.read_bytes()):
        k = r["key"]
        require(k in expected_urls and r["url"] == expected_urls[k] and k not in raw, k)
        p = folder/(k+".raw")
        require(r["status"] == 200 and digest(p) == r["sha256"], k)
        raw[k] = p.read_bytes().decode("gb18030" if k.startswith("div") else "utf-8-sig", "replace")
    for s in ETF | FUND:
        page = raw["dist"+s]
        require(s in page.split("</title>")[0] and "暂无分红信息" in page, s+" distributions")
        expected = {"512010": "2021-06-25", "512170": "2021-02-24"}.get(s, "暂无拆分信息")
        split_table = page[page.rfind("拆分详情"):].split("分红送配公告")[0]
        require(expected in split_table and len(re.findall(r"\d{4}-\d\d-\d\d", split_table)) ==
                int(s in ("512010", "512170")), s+" split")
    bars, audit = {}, {}
    for s in ETF | STOCK:
        data = json.loads(raw["em"+s])["data"]
        require(data["code"] == s, s)
        series = {}
        for line in data["klines"]:
            d, *values = line.split(",")
            if "2021-06-28" <= d <= last:
                o, c, h, l, lots, amount = map(float, values[:6])
                require(d not in series and 0 < l <= min(o,c) <= max(o,c) <= h and lots > 0, (s,d))
                series[d] = dict(open=o, close=c, high=h, low=l, shares=lots*100, amount=amount)
        bars[s] = series
        require(list(series) == sorted(series) and max(series) == last, s)
        sina = json.loads(raw["sina"+s])
        for row in sina[-100:]:
            require(all(float(row[k]) == series[row["day"]][k] for k in ("open","close","high","low")), s)
        require([r["day"] for r in sina[-100:]] == list(series)[-100:], s)
        if s in ETF:
            qq = {}
            for y in range(2021, int(last[:4])+1):
                for row in json.loads(raw[f"qq{y}_"+s])["data"]["sh"+s]["day"]:
                    if "2021-06-28" <= row[0] <= last:
                        require(row[0] not in qq, s)
                        qq[row[0]] = list(map(float, row[1:6]))
            require(qq.keys() == series.keys(), s)
            gaps = []
            for day, b in series.items():
                require(qq[day][:4] == [b[k] for k in ("open","close","high","low")], (s, day))
                volume = qq[day][4]*100
                require(volume > 0 and abs(volume/b["shares"]-1) < .01, (s,day,"volume"))
                gaps.append(abs(volume/b["shares"]-1))
                b["shares"] = min(volume,b["shares"])
            audit[s] = dict(matched=len(qq), volume_discrepancies=sum(g>0 for g in gaps),
                            largest_relative_gap=max(gaps))
        else:
            # Only the final 100 quotes enter the stock screen. Verify adjustment
            # against cash per ten shares, with effective date taken from the ex-date.
            text = " ".join(re.sub("<[^>]*>", " ", raw["div"+s]).split())
            actions = re.findall(r"[\d-]{10} 0 0 ([\d.]+) 实施 ([\d-]{10})", text)
            adj = json.loads(raw["adj"+s])["data"]["sh"+s]["qfqday"][-100:]
            require(actions and [r[0] for r in adj] == list(series)[-100:], s)
            for d, _, price, *_ in adj:
                cash = sum(float(v)/10 for v, ex in actions if d < ex <= last)
                require(abs(series[d]["close"]-cash-float(price)) < .006, (s,d))
                series[d]["adjusted"] = float(price)
            audit[s] = dict(ex_dates=[ex for v,ex in actions if adj[0][0] < ex <= last])
    days = list(bars["512010"])
    for s in ETF:
        require(list(bars[s]) == days, s)
    for s in STOCK:
        require(list(bars[s])[-100:] == days[-100:], s)
    for s in FUND:
        text = raw["nav"+s]
        fees = " ".join(re.sub("<[^>]*>", " ", raw["fee"+s]).split())
        require(f'fS_code = "{s}"' in text and s in fees and "开放申购" in fees and "开放赎回" in fees, s)
        records = json.loads(re.search(r"Data_netWorthTrend\s*=\s*([^;]+)", text)[1])
        series = {}
        for row in records:
            day = datetime.fromtimestamp(row["x"]/1000, CN).date().isoformat()
            if days[0] <= day <= last:
                require(not row["unitMoney"] and row["y"] > 0 and day not in series, (s,day))
                series[day] = dict(close=float(row["y"]))
        require(all(d in series for d in days), s)
        bars[s] = series
        audit[s] = dict(nav_days=len(days), extra_dates=sorted(series.keys()-set(days)))
    return days, bars, audit


def signal(s, days, bars, i):
    require(i >= 99, "insufficient history")
    sample = [bars[s][d] for d in days[i-99:i+1]]
    prices = [b["adjusted" if s in STOCK else "close"] for b in sample]
    avg, price = mean(prices), prices[-1]
    change = price/prices[-64]-1
    amount = min(b["amount"] for b in sample[-20:]) if s not in FUND else None
    eligible = price > avg and change > 0 and (amount is None or amount >= 1e7)
    return dict(code=s, name=(ETF | STOCK | FUND)[s], date=days[i], price=price, ma100=avg,
                return63=change, min_amount20=amount, eligible=eligible)


def choose(rows):
    passed = [r for r in rows if r["eligible"]]
    return min(passed, key=lambda r: (-r["return63"], r["code"]))["code"] if passed else ""


def screen(days, bars):
    rows = [signal(s,days,bars,len(days)-1) for s in ETF | STOCK | FUND]
    market = any(r["eligible"] for r in rows if r["code"] in ETF)
    for r in rows:
        s = r["code"]
        lot = r["price"]*100 if s not in FUND else None
        r["lot_value"] = lot
        r["screen_pass"] = r["eligible"] and (s not in STOCK or (market and lot <= CAPITAL*.05))
    return rows
