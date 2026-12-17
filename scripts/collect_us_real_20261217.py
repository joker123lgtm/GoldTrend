"""GoldTrend V7.0, 20261217. Archive US ten-year real yields for retrospective context."""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree

STORE = Path(__file__).resolve().parents[1]/'local_audit/global/us_real'
START, END = '2021-12-01', '2026-12-11'
YEARS = range(2021, 2027)
TREASURY = 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
FRED = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFII10&cosd={START}&coed={END}'


def parse(body, kind, year):
    if kind == 'xml':
        rows = [(p.findtext('{*}NEW_DATE')[:10],p.findtext('{*}TC_10YEAR'))
                for p in ElementTree.fromstring(body).iterfind('.//{*}properties')]
    else:
        reader = csv.DictReader(StringIO(body.decode('utf-8-sig')))
        if kind == 'fred':
            rows = [(r['observation_date'],r['DFII10']) for r in reader]
        else:
            rows = [(datetime.strptime(r['Date'],'%m/%d/%Y').date().isoformat(),r['10 YR']) for r in reader]
    values = {}
    for d,v in rows:
        day = date.fromisoformat(d)
        if year and day.year != year:
            raise ValueError('year mismatch')
        if not START<=d<=END or v in ('','.',None,'N/A'):
            continue
        n = Decimal(v)
        if d in values or not n.is_finite() or abs(n)>20 or day.weekday()>4:
            raise ValueError('invalid yield or date '+d)
        values[d] = str(n)
    if not values:
        raise ValueError('empty series')
    return values


def fetch(folder, kind, year):
    query = f'daily_treasury_real_yield_curve&field_tdr_date_value={year}'
    url = {'csv':TREASURY+f'daily-treasury-rates.csv/{year}/all?type={query}&page&_format=csv',
           'xml':TREASURY+'pages/xml?data='+query,'fred':FRED}[kind]
    name = f'{kind}_{year}.raw'
    info = dict(url=url,kind=kind,year=year)
    try:
        with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=12) as response:
            b = response.read(5_000_000)
            info.update(final_url=response.geturl(),received=datetime.now(timezone.utc).isoformat(),
                        sha256=sha256(b).hexdigest(),file=name)
        with (folder/name).open('xb') as f:
            f.write(b)
        series = parse(b,kind,year)
        info.update(n=len(series),first=min(series),last=max(series))
        print(kind,year,len(series),min(series),max(series),flush=True)
    except Exception as ex:
        info.update(error=str(ex),attempted=datetime.now(timezone.utc).isoformat())
        print(kind,year,str(ex)[:125],flush=True)
        series = {}
    return info,series


def run():
    folder = STORE/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    print(folder,flush=True)
    receipts,values = [],{}
    def fill(year):
        query = str(year)
        return sum(k.startswith(query) for k in values) >= (20 if year==2021 else 230)
    def good():
        return all(fill(y) for y in YEARS) and min(values)==START and max(values)==END
    with ThreadPoolExecutor(max_workers=4) as pool:
        for kind in ('csv','xml','fred'):
            if good():
                break
            jobs = [pool.submit(fetch,folder,kind,y) for y in ([0] if kind=='fred' else YEARS)
                    if not y or not fill(y) or (y==2026 and END not in values) or (y==2021 and START not in values)]
            for job in jobs:
                info,series = job.result()
                receipts.append(info)
                if any(Decimal(values[d])!=Decimal(v) for d,v in series.items() if d in values):
                    info['conflict'] = True
                    continue
                info['added'] = len(set(series)-set(values))
                values.update(series)
    report = dict(series='US 10Y real constant maturity', unit='percent',start=START,end=END,
                  script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),receipts=receipts,
                  n=len(values),counts={y:sum(k.startswith(str(y)) for k in values) for y in YEARS},
                  coverage_check=good(),first=min(values,default=None),last=max(values,default=None))
    if values:
        with (folder/'daily.csv').open('x',encoding='utf-8',newline='') as f:
            writer = csv.writer(f)
            writer.writerow(('day','value'))
            writer.writerows(sorted(values.items()))
        report['sha256'] = sha256((folder/'daily.csv').read_bytes()).hexdigest()
    with (folder/'manifest.json').open('x',encoding='utf-8') as f:
        json.dump(report,f,indent=2)
    print({k:v for k,v in report.items() if k!='receipts'})
    if not good():
        raise ValueError('insufficient coverage')


if __name__=='__main__':
    run()
