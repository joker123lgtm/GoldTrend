"""GoldTrend V7.0 N01. Pre-specified exploratory 513100 premium screens, 20261215.
Only an isolated arithmetic engine and read-only historical inputs. No paper runner.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from contextlib import closing
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
from math import fsum
from pathlib import Path
import sqlite3

from collect_premium import OUT, verify
from premium_blocks import intervals
import replay_attribution as r
from replay_attribution import require, sha

S = '513100'
RULES = ('base', 'W', 'P')
SCENARIOS = ('normal','expensive','halt','both')
INPUT = OUT/'input'/'20261215T213131177016'
PRIOR = r.STORE/'attribution'/'20261214T035642260472Z'
NAV_FILE = r.ROOT/'GoldTrend_V5.3/knowledge/20261208-cross-asset/data/513100_nav_reference.csv'
PROTOCOL = r.ROOT/'docs/v70/GoldTrend_V7.0_纳指增持检验登记_20261215.md'
PINS = {
    PROTOCOL:'1c595b447407fdbe2c068fec715e3eac045b399d07c9ec3669e2aa0a1cfe0687',
    INPUT/'manifest.json':'d0fba40962167fca387c91c0b208fd72c946074023aca693cba5ff516c376694',
    NAV_FILE:'64215e2b02713b37677285d63bb17c4da27780eb7031aad35c04546555897dd0',
    PRIOR/'daily.csv':'27ba4d2314912f24acff872cb9b19eb5014d95f13f098a2018306a6efc3aa58b',
    PRIOR/'orders.csv':'17c17128681c50b20550ab17eb9703e5fc07032b11c29e691b0a326a203f2b56',
    PRIOR/'summary.json':'d0f95ee181e524934bc8ace01147ccb7e6c54a13154ac6d6702ae64bc41abf2d',
    Path(r.__file__):'04b241bf3f0b7466bafec664135ffb2ba72b1ca3a293e24bc7cda8ce44695281',
}


def day(s):
    require(date.fromisoformat(s).isoformat() == s, 'bad date')
    return s


def evidence():
    for path, digest in PINS.items():
        require(sha(path) == digest, f'pin mismatch {path.name}')
    src = verify(INPUT)
    nav = {}
    with NAV_FILE.open(encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            d, value = day(row['nav_date']), Decimal(row['unit_nav_cny'])
            require(d not in nav and 0 < value < 100, 'invalid NAV')
            if row['provider_event_text']:
                require(d == r.SPLIT and '拆分' in row['provider_event_text'], 'review corporate action')
            nav[d] = value
    overlap = 0
    for row in src['nav']:
        d, value = day(row['FSRQ']), Decimal(row['DWJZ'])
        require(d <= r.END and 0 < value < 100 and not row['FHFCZ'], 'bad NAV supplement')
        if d in nav:
            require(nav[d] == value, 'NAV revision ' + d)
            overlap += 1
        nav[d] = value
    require(overlap == 11 and max(nav) == r.END, 'NAV overlap')
    warnings, halts, log = set(), set(), []
    for row in src['notice']:
        d, title = day(row['PUBLISHDATEDesc']), row['TITLE']
        require(row['PUBLISHDATE'][:10] == d, 'inconsistent notice date')
        if not ('2017-12-28' <= d <= r.END and '溢价' in title):
            continue
        require('纳斯达克100交易型开放式指数证券投资基金' in title and '风险' in title, 'verify notice')
        warnings.add(d)
        if '停牌' in title:
            halts.add(d)
        log.append(dict(published=d, notice_id=row['ID'], halt_title='停牌' in title, title=title))
    require({'2026-12-11', '2026-12-01'} <= halts, 'halt check')
    with closing(sqlite3.connect((r.STORE/'goldtrend.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        data = r.inputs(db)
    prior = json.loads((PRIOR/'summary.json').read_bytes())
    digest = hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    require(digest == prior['input_digest'] and r.FROZEN == prior['engine'], 'vintage drift')
    return data, nav, sorted(warnings), halts, log, digest


def flags(days, prices, nav, announcements, i, lag=3, delay=0):
    """All inputs to a decision are indexed by signal session i or earlier."""
    lo, hi = days[i-delay-1], days[i-delay]
    k = bisect_left(announcements, hi)
    notice = announcements[k-1] if k and announcements[k-1] >= lo else None
    ref = age = ratio = None
    for gap in range(lag,8):
        key = days[i-gap]
        if key in prices and key in nav:
            # Never compare a pre-split trade with post-split units, or vice versa.
            ref, age = key, gap
            ratio = Decimal(str(prices[key][1])) / nav[key] - 1
            break
    return dict(signal=days[i], notice=notice, ref=ref, age=age,
                ref_close=prices[ref][1] if ref else None, ref_nav=str(nav[ref]) if ref else None,
                deviation=float(ratio) if ref else None, W=bool(notice),
                P=ratio is not None and ratio >= Decimal('0.05'))


def schedule(data, nav, ann, slow=False):
    days = list(data[0]['518880'])
    start = days.index(r.ANCHOR)
    rows = []
    for i in range(start,len(days)-1):
        info = flags(days, data[0][S], nav, ann, i, 5 if slow else 3, int(slow))
        info['trade_day'] = days[i+1]
        for label in ('W','P'):
            info[label+'_episode'] = None
            if info[label]:
                info[label+'_episode'] = (rows[-1][label+'_episode'] if rows and rows[-1][label]
                                           else info['signal'])
        rows.append(info)
    return {x['signal']:x for x in rows}


def intercept(plan, rule, info, skipped):
    """Veto additional units only after normal cash allocation. No extra cash re-use."""
    require(plan['source'] == info['signal'], 'signal mismatch')
    if not info[rule] or plan['A'][1] <= 0:
        return
    skipped.append(dict(signal=info['signal'], episode=info[rule+'_episode'],
                        day=info['trade_day'], quantity=plan['A'][1],
                        up=plan['up'][1], limit=plan['limit'][1]))
    plan['A'][1] = 0
    # B is not scored. Keep its main buy requests aligned with the gated A orders.
    if plan['B'][1] > 0:
        plan['B'][1] = 0


def simulation(data, signals, rule, scenario, halts):
    model = r.engine(stress=scenario in ('expensive','both'))
    blocked = {(S,d) for d in halts} if scenario in ('halt','both') else set()
    skipped = []
    if rule != 'base':
        original = model.planned
        def screened(*args, **kwargs):
            plan = original(*args,**kwargs)
            intercept(plan, rule, signals[plan['source']], skipped)
            return plan
        model.planned = screened
    rows, orders = r.replay(model,*data,blocked=blocked)
    orders = [t for t in orders if t['account']=='A']
    require(len(rows) == len(signals) == 2170, 'calendar length')
    for item in skipped:
        # After the simulation only. The decision function never receives the next price.
        d = item['day']
        op, _, qty = data[0][S].get(d,(None,None,0))
        item['would_fill'] = bool(qty and (S,d) not in blocked and op < item['up']-1e-9
                                  and op <= item['limit']+1e-9)
        item['open_proxy'] = op
    return rows, orders, skipped


def match_previous(rows, orders, scenario):
    case = 'base' if scenario == 'normal' else 'cost_stress'
    for kind, observed in [('daily', rows), ('orders',orders)]:
        with (PRIOR/(kind+'.csv')).open(encoding='utf-8-sig') as f:
            original = [x for x in csv.DictReader(f) if x['case']==case and x.get('account','A')=='A']
        require(len(observed)==len(original), 'reference row count')
        for before, after in zip(original,observed):
            for k, v in after.items():
                require(before[k] == (str(v) if v is not None else ''),
                        f'baseline mismatch {case} {kind} {before["day"]} {k}')


def spells(flags):
    return sum(x and (not i or not flags[i-1]) for i,x in enumerate(flags))


def metrics(rows, orders, skipped, base):
    result = r.metrics(rows, orders, 'A')
    last = r.CAPITAL
    years = {}
    for row in rows:
        years[row['day'][:4]] = row['A_nav']
    periods = {}
    start = r.ANCHOR
    for end in ('2021','2024','2026'):
        finish = max(x['day'] for x in rows if x['day'][:4]==end)
        periods[end] = (years[end]/last)**(r.YEAR/r.elapsed(start,finish))-1
        start, last = finish, years[end]
    diffs = [x['A_q_'+S] != y['A_q_'+S] for x,y in zip(rows,base)]
    signals = [x['day'] for x in skipped]
    canceled = set(signals)
    result.update(segment_cagr=periods, different_holdings=sum(diffs), holding_spells=spells(diffs),
                  canceled_days=len(canceled), cancel_runs=spells([x['day'] in canceled for x in rows]),
                  actionable_episodes=len({x['episode'] for x in skipped if x['would_fill']}),
                  would_fill=sum(t['would_fill'] for t in skipped),
                  by_cancel_year=dict(Counter(t[:4] for t in signals)),
                  unfilled=sum(not t['filled'] for t in orders),
                  turnover=fsum(abs(t['filled'])*t['open_proxy'] for t in orders))
    return result


def relative(metric, base):
    out = {key:metric[key]-base[key] for key in
           ('cagr','ending','mdd','max_underwater','trades','cost','turnover')}
    out['segments'] = {k:v-base['segment_cagr'][k] for k,v in metric['segment_cagr'].items()}
    out['annual'] = {k[7:]:v-base[k] for k,v in metric.items() if k.startswith('return_')}
    out['net_by_asset'] = {s:v-base['net_by_asset'][s] for s,v in metric['net_by_asset'].items()}
    r.check(fsum(out['net_by_asset'].values()), out['ending'], 'net attribution')
    return out


def gates(scenarios, ci, rule):
    d = scenarios['normal'][rule]['delta']
    return dict(economic=d['cagr'] >= .002, drawdown=d['mdd']>=-.005,
                underwater=d['max_underwater']<=30,
                stresses=all(scenarios[k][rule]['delta']['cagr']>0 for k in SCENARIOS[1:]),
                stability=sum(v>0 for v in d['segments'].values())>=2,
                versus_simple=rule!='P' or d['cagr']>scenarios['normal']['W']['delta']['cagr'],
                paired_interval=ci['63'][rule][0]>0)


def run():
    data, nav, ann, halts, notices, digest = evidence()
    normal = schedule(data,nav,ann)
    delayed = schedule(data,nav,ann,True)
    common = set(data[0][S]) & set(nav)
    sessions = set(list(data[0]['518880'])) & set(x['trade_day'] for x in normal.values())
    result = dict(study='N01_exploratory', through=r.END, anchor=r.ANCHOR, input_digest=digest,
                  pins={p.name:h for p,h in PINS.items()}, engine=r.FROZEN,
                  scripts={x.name:sha(x) for x in (Path(__file__), Path(__file__).with_name('premium_blocks.py'),
                                                  Path(__file__).with_name('collect_premium.py'))},
                  counts=dict(announcements=len(notices), warning_dates=len(ann), halt_dates=len(halts),
                              halt_trading_dates=len(halts & sessions), nav_rows=len(nav),
                              price_days=len(sessions & set(data[0][S])), common_days=len(common & sessions)))
    for k, m in [('standard',normal),('extra_lag',delayed)]:
        result['counts'][k] = dict(age=dict(Counter(str(s['age']) for s in m.values())),
                                    W=sum(x['W'] for x in m.values()), P=sum(x['P'] for x in m.values()))
    cases = result['cases'] = {}
    paired, log, ledger, orders_csv = {}, [], [], []
    ref_rows = None
    for case in (*SCENARIOS, 'extra_lag'):
        states = cases[case] = {}
        for rule in RULES:
            if case == 'extra_lag' and rule == 'base':
                base = ref_rows
                states[rule] = cases['normal'][rule]
                continue
            rows, orders, skipped = simulation(data, delayed if case=='extra_lag' else normal, rule,case,halts)
            if rule == 'base':
                base = rows
                if case in ('normal','expensive'):
                    match_previous(rows, orders, case)
                if case == 'normal':
                    ref_rows = rows
            if case == 'normal':
                paired[rule] = [r.CAPITAL] + [row['A_nav'] for row in rows]
            stats = metrics(rows,orders,skipped,base)
            states[rule] = stats
            if rule != 'base':
                stats['delta'] = relative(stats,states['base'])
            log.extend(dict(scenario=case,rule=rule,**x) for x in skipped)
            orders_csv.extend(dict(scenario=case,rule=rule,**x) for x in orders)
            for x in rows:
                ledger.append(dict(scenario=case,rule=rule,day=x['day'],
                                   **{k:v for k,v in x.items() if k.startswith('A_')}))
        print(case, 'completed',flush=True)
    ci = result['intervals'] = intervals(paired, r.elapsed(r.ANCHOR,r.END)/r.YEAR)
    result['gates'] = {rul:gates(cases,ci,rul) for rul in ('P','W')}
    output = OUT/'runs'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    output.mkdir(parents=True)
    for tag, rows in [('announcements',notices),('signals',list(normal.values())),
                      ('extra_lag',list(delayed.values())),('veto',log),('daily',ledger),('orders',orders_csv)]:
        if rows:
            r.write_csv(output/(tag+'.csv'),rows)
    with (output/'summary.json').open('x',encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False,allow_nan=False,indent=2)
    print(output, result['gates'])
    return result


if __name__ == '__main__':
    run()
