"""J01. Match common-state guards to the first tradeable opening, ex post only."""
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean

import joint_events_20261219 as events
import joint_guard_20261219 as guard
from replay_attribution import STORE, check, require, sha, write_csv

SOURCE = STORE/'joint_loss/20261218T164103470817Z/summary.json'
PIN = 'bdbebf8a5f6f1263856005115668654638f2be6bf3c2e9df2a625e9a154e3638'
AUDIT = '5911676cea0607861b133413dab50e53dbf0de56f326bc14d77789b388d8a34f'


def attach(row,days):
    require(len(days)==events.HORIZON and [int(x['step']) for x in days]==list(range(1,6))
            and days[0]['day']==row['open_day'] and days[-1]['day']==row['end']
            and all(x['start']==row['day'] for x in days),'event alignment')
    result = dict(row)
    for p in 'UPR':
        series = [float(x[p+'_nav'])/row['open_nav']-1 for x in days]
        if p=='U':
            check(series[-1],row['post'],'baseline return')
            check(min(0.,*series),row['worst'],'baseline low')
        result[p+'_post'] = series[-1]
        result[p+'_worst'] = min(0.,*series)
        result[p+'_cost'] = sum(float(x[p+'_fee']) for x in days)
        result[p+'_change'] = any(x[p+'_fills']!=x['U_fills'] for x in days)
        result[p+'_gap'] = series[-1]-row['post']
        result[p+'_low_gap'] = result[p+'_worst']-row['worst']
        if not result[p+'_change']:
            check(result[p+'_gap'],0,'unexplained end difference')
            check(result[p+'_low_gap'],0,'unexplained worst difference')
    return result


def group(rows):
    if not rows:
        return dict(n=0)
    fields = ('gap','post','worst','P_gap','R_gap','P_low_gap','R_low_gap')
    return dict(n=len(rows),both=sum(x['both'] for x in rows),
                means={k:mean(x[k] for x in rows) for k in fields},
                changed={p:sum(x[p+'_change'] for x in rows) for p in 'PR'},
                better={p:sum(x[p+'_gap']>1e-10 for x in rows) for p in 'PR'},
                worse={p:sum(x[p+'_gap']< -1e-10 for x in rows) for p in 'PR'})


def run():
    require(sha(SOURCE)==PIN and sha(Path(events.__file__))==AUDIT,'audit inputs')
    summary = json.loads(SOURCE.read_bytes())
    require(sha(Path(guard.__file__))==summary['script'] and
            sha(guard.PLAN)==summary['protocol'],'study pins')
    _,data,_,_,digest = guard.study.inputs()
    require(digest==summary['inputs'],'market vintage')

    def load(key):
        file = SOURCE.parent/(key+'.csv')
        require(sha(file)==summary['files'][key],'changed table')
        with file.open(encoding='utf-8-sig',newline='') as f:
            return list(csv.DictReader(f))
    export,results = [],{}
    for b in 'BW':
        daily = [{k:(v if k=='day' else float(v)) for k,v in row.items()}
                 for row in load('normal_'+b+'U_daily')]
        marks = {x['day']:x['A_nav'] for x in daily}
        sample,skipped = events.audit(data,dict(daily=daily),summary['starts'])
        forks = load(b+'U_forks')
        for x in forks:
            check(float(x['U_nav']),marks[x['day']],'fork baseline mark')
        rows = [attach(row,[x for x in forks if x['start']==row['day']]) for row in sample]
        export.extend(dict(model=b,**row) for row in rows)
        results[b] = dict(all=group(rows),skipped=skipped,
            positive=group([x for x in rows if x['post']>0]),
            negative=group([x for x in rows if x['post']<0]),
            flat=group([x for x in rows if x['post']==0]),
            both=group([x for x in rows if x['both']]))
    return dict(source=PIN,audit=AUDIT,script=sha(Path(__file__)),results=results,
                events=guard.study.batch.csv_digest(export)),export


if __name__=='__main__':
    summary,rows = run()
    out = STORE/'joint_loss'/'impact'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    write_csv(out/'events.csv',rows)
    require(sha(out/'events.csv')==summary['events'],'event hash')
    with (out/'summary.json').open('x',encoding='utf8') as f:
        json.dump(summary,f,indent=2,allow_nan=False)
    print(out,sha(out/'summary.json'))
