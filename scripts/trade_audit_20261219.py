"""T01. Reconcile rapid resales and consecutive blocked additions to the pinned replay."""
import csv
from datetime import datetime, timezone
from itertools import groupby
import json
from math import fsum
from pathlib import Path

from replay_attribution import STORE, sha, require, write_csv
import trade_churn_20261219 as churn
import trade_filter_20261219 as trade

SOURCE = STORE/'trade_filter/20261218T162800058624Z/summary.json'
PIN = 'dbe8725eed4fc65ea7083cd6aff78c91fb3f9367c2df9a8182d15cafd88a6c14'


def summarize(trades):
    cash = {k:fsum(r[k] for r in trades) for k in ('principal','gross','fees','net')}
    by_buy = {}
    for row in trades:
        key = row['symbol'],row['buy_day']
        by_buy[key] = by_buy.get(key,0.)+row['net']
    return dict(**cash, buys=len(by_buy), by_buy=[dict(symbol=s,day=d,net=v)
                 for (s,d),v in sorted(by_buy.items())])


def runs(daily,events):
    index = {x['day']:j for j,x in enumerate(daily)}
    result = []
    for s in churn.SYMBOLS:
        positions = [index[x['signal_day']] for x in events
                     if x['symbol']==s and x['skipped']=='True']
        for _,items in groupby(enumerate(positions),lambda t:t[1]-t[0]):
            ids = [i for j,i in items]
            result.append(dict(symbol=s,start=daily[ids[0]]['day'],
                               end=daily[ids[-1]]['day'],signals=len(ids)))
    return sorted(result,key=lambda x:x['start'])


def run():
    require(sha(SOURCE)==PIN,'T01 result changed')
    result = json.loads(SOURCE.read_bytes())
    require(sha(trade.PLAN)==result['protocol'] and sha(Path(trade.__file__))==result['script'],
            'T01 inputs changed')
    def read(key):
        file = SOURCE.parent/(key+'.csv')
        require(sha(file)==result['files'][key], 'T01 file changed')
        with file.open(encoding='utf-8-sig',newline='') as f:
            return list(csv.DictReader(f))
    totals,export = {},[]
    for name in result['metrics']['normal']:
        tables = {k:read('normal_'+name+'_'+k) for k in ('daily','orders','events')}
        all_main,pairs = churn.audit(tables)
        events = tables['events']
        buys = {(r['symbol'],r['day']):int(r['filled']) for r in events if int(r['filled'])>0}
        activity = result['activity']['normal'][name]
        require(len(buys)==activity['filled'],'eligible purchase count')
        for r in pairs:
            r['small_add'] = (r['symbol'],r['buy_day']) in buys
            export.append(dict(case=name,**r))
        blocked = runs(tables['daily'],events)
        require(sum(x['signals'] for x in blocked)==activity['blocked'],'event count')
        sub = summarize([r for r in pairs if r['small_add']])
        require(sub['buys']<=len(buys),'matched purchases')
        totals[name] = dict(all_main=all_main, small_buys=len(buys), small_resold=sub, blocked=blocked)
    report = dict(version='V7.0 T01 20261219',input=PIN,script=sha(Path(__file__)),
                  audit=sha(Path(churn.__file__)),cases=totals,
                  matches=trade.study.batch.csv_digest(export))
    return report, export


if __name__=='__main__':
    report,rows = run()
    out = STORE/'trade_filter'/'audit'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    write_csv(out/'matches.csv',rows)
    require(sha(out/'matches.csv')==report['matches'],'pair digest')
    with (out/'summary.json').open('x',encoding='utf8') as f:
        json.dump(report,f,indent=2,allow_nan=False)
    print(out,sha(out/'summary.json'))
