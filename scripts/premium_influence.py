"""GoldTrend V7.0 N01 post-hoc influence diagnostic (20261215). No rule selection."""
from datetime import datetime, timezone
import json
import csv
from collections import defaultdict
import premium_study as p

MAIN = p.OUT/'runs'/'20261215T133408055633Z'


def omit(signals, rule, episode):
    # Remove the entire contiguous gate, including signal days without a buy.
    return {d: (dict(v, **{rule:False}) if v[rule+'_episode']==episode else v)
            for d,v in signals.items()}


def run():
    require = p.require
    summary = MAIN/'summary.json'
    require(p.sha(summary)=='919d4b963fd3485af24709426f956af2c6570dc5945949480cd388a4284eaa2d',
            'unexpected N01 result')
    parent = json.loads(summary.read_bytes())
    require(parent['scripts']['premium_study.py']==p.sha(p.Path(p.__file__)), 'study source changed')
    data, nav, ann, halts, _, digest = p.evidence()
    require(digest==parent['input_digest'],'changed input')
    signals = p.schedule(data,nav,ann)
    normal = parent['cases']['normal']
    results=[]
    sets={}
    with (MAIN/'veto.csv').open(encoding='utf-8-sig') as f:
        previous = list(csv.DictReader(f))
    for rule in ('W','P'):
        rows, _, skipped = p.simulation(data, signals, rule, 'normal', halts)
        p.r.check(rows[-1]['A_nav'],normal[rule]['ending'],'parent ending')
        episodes=defaultdict(list)
        for t in skipped:
            episodes[t['episode']].append(t['day'])
        sets[rule]={t['day'] for t in skipped}
        require(sets[rule]=={t['day'] for t in previous if t['rule']==rule and t['scenario']=='normal'},
                'cancellation list changed')
        for key, dates in episodes.items():
            counter = omit(signals,rule,key)
            daily, orders, _ = p.simulation(data,counter,rule,'normal',halts)
            m = p.r.metrics(daily,orders,'A')
            results.append(dict(rule=rule,gate_from=key,
                gate_to=max(d for d,x in signals.items() if x[rule+'_episode']==key),
                first_cancel=min(dates),last_cancel=max(dates),cancel_days=len(dates),
                remaining_cagr_gap=m['cagr']-normal['base']['cagr'],
                remaining_net_gain=m['ending']-normal['base']['ending'],
                change_due_to_gate=normal[rule]['ending']-m['ending'],
                remaining_mdd=m['mdd'],underwater=m['max_underwater']))
    out=p.OUT/'influence'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True)
    p.r.write_csv(out/'omit.csv',results)
    with (out/'source.json').open('x',encoding='utf-8') as f:
        json.dump(dict(parent=MAIN.name,parent_sha=p.sha(summary),code=p.sha(p.Path(__file__)),
                       shared_cancel_days=len(sets['W'] & sets['P']),post_hoc=True),f,indent=2)
    print(out)
    for row in results:
        print(row['rule'],row['gate_from'],row['cancel_days'],round(row['remaining_net_gain'],2),
              round(row['remaining_cagr_gap']*100,5))


if __name__=='__main__':
    run()
