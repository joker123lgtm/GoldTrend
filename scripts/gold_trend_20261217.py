"""GoldTrend V7.0 G02, 20261217. Paired five-year gold trend ablations."""
from datetime import datetime, timezone
import json
from math import fsum, sqrt
from pathlib import Path
from statistics import mean, stdev

import allocation_blocks as blocks
import global_replay_20261217 as g
import gold_venue_20261217 as venue
from gold_venue_20261217 import GOLD,OTHER
import premium_study as p
import replay_attribution as r
from replay_attribution import require, check, sha

PROTOCOL = r.ROOT/'docs/v70/GoldTrend_V7.0_黄金趋势与换标检验登记_20261217.md'
REG = '2a48d0774cec52fdecaccc6dcf9de1f2e5ecafb589d56492f9f125f9f533f907'
G01 = g.OUT/'20261217T033607801040Z'
G01HASH = 'a54116c25c3b75100b34da459f1c4117e1c27fd6353acd120d300a95b6c29e1f'
OUT = r.STORE/'gold_trend'
PAIRS = tuple((s+'B',s+k) for s in (GOLD,OTHER) for k in ('V','S'))


def rule_signal(rule,signal,hist,reference=None):
    if rule=='B':
        return signal
    require(rule in ('S','V','H'),'unknown rule')
    if rule=='H':
        require(reference['day']==hist[-1][0],'mismatched reference date')
        return dict(signal,target=[reference['gold'],reference['nas']])
    vote = 1.
    if rule=='S':
        require(len(hist)>=120,'short price history')
        vote = float(fsum(row[2][0] for row in hist[-30:])/30 >
                     fsum(row[2][0] for row in hist[-120:])/120)
    vg,vn = signal['sigma']
    new_gold = min(1.,vote*.12/vg)*min(vg,vn)/vg
    return dict(signal,votes=vote,target=[new_gold,signal['target'][1]])


def drawdown(days,nav,rows,asset):
    high,worst = 0,0
    begin = trough = 0
    for j,v in enumerate(nav):
        if v>=nav[high]:
            high = j
        if v/nav[high]-1<worst:
            worst,begin,trough = v/nav[high]-1,high,j
    end = next((i for i in range(trough,len(nav)) if nav[i]>=nav[begin]),len(nav)-1)
    def component(i,j):
        return fsum(float(x['A_pnl_'+asset]) for x in rows[i:j])/nav[i]
    return dict(peak=days[begin],low=days[trough],end=days[end],recovered=nav[end]>=nav[begin],
                loss=worst,gold_drop=component(begin,trough),bounce=nav[end]/nav[trough]-1,
                gold_bounce=component(trough,end))


def summarize(api,rows,orders,trace,days,asset,series):
    metrics = api.metrics(rows,orders,'A')
    nav = [api.CAPITAL]+[v['A_nav'] for v in rows]
    weights = [v['A_q_'+asset]*series[asset][v['day']][1]/v['A_nav'] for v in rows]
    require(len(weights)==len(days)-1 and 0<=min(weights)<=max(weights)<=1,'invalid exposure')
    peak = max(nav)
    last_peak = max(i for i,v in enumerate(nav) if v==peak)
    m = {k:v for k,v in metrics.items() if not k.startswith('return_')}
    m.update(vol=stdev(b/a-1 for a,b in zip(nav,nav[1:]))*sqrt(252),
             unfilled=len(orders)-m['trades'],pending_days=r.elapsed(days[last_peak],r.END),
             mean_gold=mean(weights),in_gold=sum(w>0 for w in weights),
             mean_tg=mean(x['gold'] for x in trace),
             gold_trades=sum(t['symbol']==asset and bool(t['filled']) for t in orders),
             gold_cost=fsum(t['cost'] for t in orders if t['symbol']==asset),
             drawdown=drawdown(days,nav,rows,asset))
    check(m['drawdown']['loss'],m['mdd'],'drawdown')
    if days[0]==g.START:
        m['segments'] = g.slices(days,nav)
        for i,j in g.windows(days):
            m['segments'][days[j]].update(mean_gold=mean(weights[i:j]),
                gold_net=fsum(x['A_pnl_'+asset] for x in rows[i:j])/nav[i])
    else:
        cut = days.index(g.START)
        m['before'] = (nav[cut]/nav[0])**(r.YEAR/r.elapsed(days[0],g.START))-1
        m['continued'] = (nav[-1]/nav[cut])**(1/g.YEARS)-1
    return m,nav


def simulate(data,halts,scenario,asset,rule,reference,prior=False):
    require(scenario in p.SCENARIOS and asset in (GOLD,OTHER),'unexpected case')
    api = g.replay_module()
    if prior:
        api.ANCHOR = r.ANCHOR
    model = api.engine(stress=scenario in ('expensive','both'))
    blocked = {('513100',d) for d in halts} if scenario in ('halt','both') else set()
    event = None
    if asset==OTHER:
        event = venue.install(api,model)
        blocked.update((OTHER,d) for d in venue.ZERO)
    original,trace = model.targets,[]

    def signals(hist,changes,turn):
        day = hist[-1][0]
        s = rule_signal(rule,original(hist,changes,turn),hist,reference[day] if rule=='H' else None)
        trace.append(dict(day=day,weak=s['weak'],bp=s['fed_bp'],gold=s['target'][0],nas=s['target'][1]))
        return s

    model.targets = signals
    rows,all_orders = api.replay(model,*data,blocked=blocked)
    orders = [x for x in all_orders if x['account']=='A']
    days = [d for d in data[0][GOLD] if d>=api.ANCHOR]
    require(len(days)==(2171 if prior else 1213) and [x['day'] for x in rows]==days[1:]
            and [x['day'] for x in trace]==days[:-1],'trace alignment')
    require(all((x['symbol'],x['day']) not in blocked or x['filled']==0 for x in orders),'blocked fill')
    if asset==OTHER:
        require(event and 'A' in event,'missing conversion')
        first = days.index(venue.EX)
        require(rows[first-2]['A_q_'+asset]==event['A']['before'],'old units')
        net = sum(t['filled'] for t in orders if t['day']==venue.EX and t['symbol']==OTHER)
        require(rows[first-1]['A_q_'+asset]==event['A']['after']+net,'new units')
    m,nav = summarize(api,rows,orders,trace,days,asset,data[0])
    if event:
        m['action'] = event
    return m,nav,dict(daily=[{k:v for k,v in row.items() if k=='day' or k.startswith('A_')}
                             for row in rows],orders=orders,signals=trace)


def pass_tests(key,delta,continuity,ci):
    d = delta['normal'][key]
    tests = dict(net=d['cagr']>=.002,depth=d['mdd']>=-.005,recovery=d['max_underwater']<=30,
                 vol=d['vol']<=.005,breadth=sum(y>0 for y in d['ret'].values())>=3,
                 leave_out=min(d['without'].values())>0,legacy=continuity[key]>0,
                 stress=all(delta[s][key]['cagr']>0 for s in p.SCENARIOS if s!='normal'))
    return dict(tests=tests,economic=all(tests.values()),statistical=ci['63'][key][0]>0)


def joint_tests(verdicts):
    """A second vehicle can veto a claim, never give a second independent sample."""
    return {rule:{gate:all(verdicts[s+'B-'+s+rule][gate] for s in (GOLD,OTHER))
                  for gate in ('economic','statistical')} for rule in ('V','S')}


def run():
    require(sha(PROTOCOL)==REG and sha(G01/'summary.json')==G01HASH,'review prior versions')
    prior = json.loads((G01/'summary.json').read_bytes())
    require(sha(Path(g.__file__))==prior['script'] and sha(Path(blocks.__file__))==prior['statistics'],
            'G01 inputs changed')
    data,_,_,halts,_,digest = p.evidence()
    require(digest==prior['inputs'] and sha(g.A01/'manifest.json')==prior['archive'],'daily vintage')
    old = json.loads((g.A01/'manifest.json').read_bytes())
    require(sorted(halts)==old['halts'],'review blocked days')
    data[0][OTHER],info = venue.load(data[0])
    folder = OUT/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True,exist_ok=False)
    print(folder,flush=True)
    cases,paths,files,delta = {},{},{},{}
    for scenario in (*p.SCENARIOS,'legacy'):
        extended = scenario=='legacy'
        results = cases[scenario] = {}
        reference = None
        for asset in (GOLD,OTHER):
            for rule in ('BSV' if extended or asset==GOLD else 'BSVH'):
                name = asset+rule
                m,nav,records = simulate(data,halts,('normal' if extended else scenario),
                                         asset,rule,reference,extended)
                if name==GOLD+'B':
                    reference = {x['day']:x for x in records['signals']}
                if scenario=='normal':
                    paths[name] = nav
                results[name] = m
                for suffix,items in records.items():
                    file = folder/(scenario+'_'+name+'_'+suffix+'.csv')
                    r.write_csv(file,items)
                    files[file.name] = sha(file)
                    if name==GOLD+'B':
                        if not extended:
                            require(files[file.name]==prior['files'][scenario+'_B_'+suffix+'.csv'],
                                    'G01 mismatch '+file.name)
                        elif suffix in ('daily','orders'):
                            require(files[file.name]==old['paths']['normal_B']['files'][suffix+'.csv'],
                                    'A01 mismatch '+file.name)
        if not extended:
            delta[scenario] = {b+'-'+c:g.delta(results[b],results[c]) for b,c in PAIRS}
        print(scenario,'reconciled',flush=True)
    continuity = {b+'-'+c:cases['legacy'][b]['continued']-cases['legacy'][c]['continued'] for b,c in PAIRS}
    ci = blocks.intervals(paths,g.YEARS,PAIRS,seed=20261217)
    verdicts = {key:pass_tests(key,delta,continuity,ci) for key in continuity}
    result = dict(protocol=REG,g01=G01HASH,inputs=digest,alternative=info,script=sha(Path(__file__)),
                  venue=sha(Path(venue.__file__)),cases=cases,delta=delta,ci=ci,continuity=continuity,
                  verdicts=verdicts,joint=joint_tests(verdicts),files=files)
    with (folder/'summary.json').open('x',encoding='utf8') as f:
        json.dump(result,f,indent=2,allow_nan=False)


if __name__=='__main__':
    run()
