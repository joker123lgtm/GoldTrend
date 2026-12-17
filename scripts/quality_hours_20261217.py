"""GoldTrend V7.0 Q01 20261217. Offline intraday reconciliation, no execution claims."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from functools import lru_cache
import sqlite3

import allocation_hours as a
import replay_attribution as r
from replay_attribution import require
from quality_daily_20261217 import tick as ticks

FIVE = {
    '159985':'d4f69b909794c25f86488ce3cf19aca7275a25f86c72af7241039cc061612b90',
    '510880':'72118e16f44caefdf223bb90f50c2b337ec63f673f5c8501b499f70a97a46bb6',
    '511260':'357575f85f00197238baeea93dd3092b6516ec988808e29624008b9ec046a5a8',
    '513100':'2e4b978dac31be9f9068ea67c8ac911f058ee06265a4a9e443e83b8dfe951d7d',
    '518880':'5d58402d4f431491a781589deb407760114b3c38cb710261cc50ede4ecf5040f',
}
EVENT = ('513100','2026-12-01')


def bar(values):
    require(values is not None and type(values[4]) is int and values[4]>0,'quantity')
    o,h,l,c = map(ticks,values[:4])
    require(l<=min(o,c)<=max(o,c)<=h,'OHLC order')
    return o,h,l,c,values[4]


def combine(seq):
    return (seq[0][0],max(b[1] for b in seq),min(b[2] for b in seq),
            seq[-1][3],sum(b[4] for b in seq))


def five_minutes(days):
    result,edges = defaultdict(list),{}
    with closing(sqlite3.connect((r.STORE/'goldtrend.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        for s,digest in FIVE.items():
            path = r.STORE/'raw'/f'minutes_{s}_{digest}.raw'
            require(r.sha(path)==digest,'5m snapshot changed '+s)
            rows = db.execute("""SELECT t,o,h,l,c,shares,hash FROM quotes
                WHERE provider='minutes' AND symbol=? AND received<=? AND t>=? AND t<?
                ORDER BY t""",(s,r.VINTAGE,a.START,r.END+'z')).fetchall()
            parsed = [(stamp,*row[3:],digest) for stamp,row in
                      a.parse_quotes('minutes_'+s,path.read_bytes(),r.END) if stamp>=a.START]
            require(rows and rows==parsed,'5m table or order changed '+s)
            edges[s] = rows[0][0][:10]
            for t,*values,_ in rows:
                require(t[:10] in days,'5m calendar')
                result[s,t[:10]].append((t[11:],bar(values)))
    return result,edges


@lru_cache(maxsize=4)
def expected_slots(hour):
    end = datetime.strptime(hour,'%H:%M:%S')
    return tuple((end-timedelta(minutes=m)).strftime('%H:%M:%S') for m in range(55,-1,-5))


def compare_five(hourly,five,edge,sina):
    """Only complete 12-bar groups can corroborate a same-provider hour."""
    out = dict(five_bars=len(five),five_first_slot=five[0][0] if five else '',
               five_last_slot=five[-1][0] if five else '',five_status='missing',
               five_hours=0,five_hour_matches=0,five_open_gap_ticks=None,
               five_close_gap_ticks=None,five_sina_volume_gap=None)
    if not five:
        return out
    if edge:
        return dict(out,five_status='truncated_first_day')
    if not hourly or [slot for slot,_ in five]!=[m for h,_ in hourly for m in expected_slots(h)]:
        return dict(out,five_status='slot_conflict')
    matches = sum(combine([b for _,b in five[i*12:(i+1)*12]])==bar60
                  for i,(_,bar60) in enumerate(hourly))
    all_day = combine([b for _,b in five])
    return dict(out,five_status='matched_hourly' if matches==len(hourly) else 'bar_conflict',
                five_hours=len(hourly),five_hour_matches=matches,
                five_open_gap_ticks=all_day[0]-sina[0],five_close_gap_ticks=all_day[3]-sina[3],
                five_sina_volume_gap=all_day[4]-sina[4])


def summarize(rows):
    out = dict(days=len(rows),bars=sum(x['bars'] for x in rows),
               halted=sum(x['halt_notice'] for x in rows),a02_usable=sum(x['a02_usable'] for x in rows))
    for field in ('open','close'):
        gaps = [abs(x[field+'_gap_ticks']) for x in rows if x[field+'_gap_ticks'] is not None]
        bad = sum(x>0 for x in gaps)
        out[field] = dict(observed=len(gaps),different=bad,exact=gaps.count(0),
                          one=gaps.count(1),larger=sum(x>1 for x in gaps),
                          max_ticks=max(gaps,default=None),sum_ticks=sum(gaps),
                          rate=bad/len(gaps) if gaps else None)
    return out


def run(inputs=None):
    _,_,days,daily,hours,halts = a.inputs() if inputs is None else inputs
    five,edges = five_minutes(days)
    rows,focus = [],{}
    for s in a.src.SYMBOLS:
        for day in days:
            key = s,day
            pair = daily[key]
            tx,sina = bar(pair['tencent']),bar(pair['sina'])
            obs = a.assess(s,day,pair,hours[key],halts)
            h = [(slot,bar(b)) for slot,b in hours[key]]
            slots = [slot for slot,_ in h]
            require(slots==[t for t in a.SLOTS if t in slots],'unexpected 60m slots')
            agg = combine([b for _,b in h]) if h else None
            row = dict(symbol=s,day=day,regime=obs['regime'],bars=len(h),
                       first_slot=obs['first_slot'],last_slot=slots[-1] if h else '',
                       halt_notice=s=='513100' and day in halts,
                       daily_open_ticks=tx[0],daily_close_ticks=tx[3],
                       first_open_ticks=agg[0] if agg else None,last_close_ticks=agg[3] if agg else None,
                       open_gap_ticks=agg[0]-tx[0] if agg else None,
                       close_gap_ticks=agg[3]-tx[3] if agg else None,
                       first_hour_shares=h[0][1][4] if h else None,
                       hour_sina_volume_gap=obs['volume_gap'],a02_usable=obs['usable'],
                       a02_issues=obs['issues'],**compare_five(h,five[key],day==edges[s],sina))
            rows.append(row)
            if key==EVENT:
                focus = dict(summary=row,tx_daily=tx,sina_daily=sina,hourly=h,
                             five=five[key],five_total=combine([b for _,b in five[key]]))
    report = dict(units='O,H,L,C integer ticks (CNY 0.001), volume in shares. Gap = intraday minus daily.',
                  hourly_manifest_sha256=a.HOUR_HASH,minute_sha256=FIVE,
                  overall=summarize(rows),groups={},symbols={},event=focus,
                  open_conflicts=[x for x in rows if x['open_gap_ticks']],
                  five=dict(edges=edges,observed_days=sum(bool(x['five_bars']) for x in rows),
                            complete_days=sum(x['five_hours']>0 for x in rows),
                            hours=sum(x['five_hours'] for x in rows),
                            matched=sum(x['five_hour_matches'] for x in rows),
                            close_conflict_days=sum(bool(x['five_close_gap_ticks']) for x in rows),
                            volume_conflict_days=sum(bool(x['five_sina_volume_gap']) for x in rows)))
    for group in ('SH_before','SH_after','SZ'):
        report['groups'][group] = summarize([x for x in rows if x['regime']==group])
    for symbol in a.src.SYMBOLS:
        report['symbols'][symbol] = summarize([x for x in rows if x['symbol']==symbol])
    return report,rows
