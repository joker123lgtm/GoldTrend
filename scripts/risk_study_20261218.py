"""GoldTrend V7.0 R01. Offline volatility experiment, 20261218."""
from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import json
from statistics import mean

import replay_batch_20261217 as batch
import risk_forecast_20261218 as risk
import risk_execution_20261218 as execution
import replay_attribution as r
from replay_attribution import require, sha, check

PROTOCOL = r.ROOT / 'docs/v70/GoldTrend_V7.0_动态波动率检验登记_20261218.md'
PIN = '0118171f5d03e1fd96a75b3c6a8fe96168bd17b9a1f2dabe95a60115222dd46d'
FUNDS = ('518880', '159934')
CONTRASTS = 'DB WB EB ED EW GB GD GE KB KD KE'.split()
PAIRS = tuple((s+a,s+b) for s in FUNDS for a,b in CONTRASTS)
EVENTS = (('01-29','03-31'),('03-31','06-01'),('08-28','11-25'),('11-25','12-11'))


def inputs():
    require(sha(PROTOCOL) == PIN, 'review R01 protocol')
    data,_,_,halts,_,digest = batch.gold.p.evidence()
    prior, initial = batch.verify_inputs(digest, halts)
    spec = importlib.util.spec_from_file_location('r01_g02',batch.gold.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    require(sha(module.PROTOCOL) == module.REG == prior['protocol'], 'G02 registration')
    require(sha(Path(module.blocks.__file__)) == initial['statistics'], 'statistic code')
    require(sha(Path(module.venue.__file__)) == prior['venue'], 'corporate action model')
    data[0][module.OTHER],info = module.venue.load(data[0])
    require(info == prior['alternative'] and len(halts) == 101, 'input mismatch')
    return module, data, halts, prior, digest


def replay(gold, data, halts, asset, rule, scenario):
    tape = {}
    def apply(name, original, hist, reference):
        require(rule == name and hist[-1][0] not in tape, 'duplicate signal')
        updated = risk.forecast(name, original, hist)
        a,b = updated['sigma']
        tape[hist[-1][0]] = {'cutoff':updated['vol_date'], asset:a, '513100':b}
        return updated

    # gold is an isolated copy of the verified offline G02 module.
    gold.rule_signal = apply
    old = scenario == 'legacy'
    metrics, nav, tables = gold.simulate(data, halts, 'normal' if old else scenario,
                                        asset, rule, None, old)
    require(list(tape) == [t['day'] for t in tables['signals']], 'missing forecast')
    if not old:
        marks = {x['day']: x['A_nav'] for x in tables['daily']}
        metrics['risk_windows'] = {a+'_'+b: marks['2026-'+b]/marks['2026-'+a]-1 for a,b in EVENTS}
        metrics['mean_nas'] = mean(x['A_q_513100'] * data[0]['513100'][x['day']][1] / x['A_nav']
                                   for x in tables['daily'] if x['day'] != r.SPLIT)
    return metrics, nav, tables, tape


def run():
    gold, data, halts, prior, digest = inputs()
    cases, paths, delta, checked, hashes = {}, {}, {}, {}, {}
    forecasts, daily, exports = {}, {}, {}
    for mode in (*gold.p.SCENARIOS,'legacy'):
        case = cases[mode] = {}
        for asset in FUNDS:
            for rule in risk.RULES:
                name = asset+rule
                m, nav, tables, tape = replay(gold, data, halts, asset, rule, mode)
                prefix = mode+'_'+name
                if rule == 'B':
                    checked.update(batch.validate_tables(tables,batch.G02,prefix,prior))
                    require(all(m[k]==v for k,v in prior['cases'][mode][name].items()), 'B metrics')
                    benchmark = tables
                else:
                    hashes[prefix] = {k:batch.csv_digest(v) for k,v in tables.items()}
                audit = execution.audit(tables, benchmark, halts, gold=asset)
                check(audit['cost'],m['cost'],'total costs')
                require(audit['trades']==m['trades'], 'trade count')
                m['execution'] = audit
                case[name] = m
                if mode == 'normal':
                    paths[name] = nav
                    if asset == FUNDS[0]:
                        forecasts[rule], daily[rule] = tape, tables['daily']
                        exports[rule+'_orders.csv'] = tables['orders']
                        exports[rule+'_daily.csv'] = tables['daily']
                        exports[rule+'_forecasts.csv'] = [dict(row,**tape[row['day']])
                                                          for row in tables['signals']]
        if mode != 'legacy':
            delta[mode] = {a+'-'+b:gold.g.delta(case[a],case[b]) for a,b in PAIRS}
        print(mode, 'reconciled',flush=True)
    require(len(checked)==30 and len(hashes)==50, 'incomplete study')
    diagnostics,fixed,events = risk.diagnostics(data[0],gold.g.START,forecasts,daily)
    exports.update({'fixed.csv':fixed,'shocks.csv':events})
    legacy = cases['legacy']
    continuity = {a+'-'+b:legacy[a]['continued']-legacy[b]['continued'] for a,b in PAIRS}
    ci = gold.blocks.intervals(paths,gold.g.YEARS,PAIRS,seed=20261218)
    verdicts = {k:gold.pass_tests(k,delta,continuity,ci) for k in continuity}
    gates = {}
    for rule in risk.RULES[1:]:
        pairs = [a+'-'+b for a,b in PAIRS if a.endswith(rule)]
        gates[rule] = {field:all(verdicts[k][field] for k in pairs)
                       for field in ('economic','statistical')}
    scripts = {Path(f).name:sha(Path(f)) for f in
               (__file__,risk.__file__,execution.__file__,batch.__file__,gold.__file__)}
    result = dict(version='R01',protocol=PIN,inputs=digest,scripts=scripts,g02=batch.GHASH,
                  checked=checked,candidates=hashes,diagnostics=diagnostics,cases=cases,
                  delta=delta,continuity=continuity,ci=ci,verdicts=verdicts,gates=gates,
                  files={name:batch.csv_digest(rows) for name,rows in exports.items()})
    return result, exports


if __name__ == '__main__':
    result, exports = run()
    out = r.STORE/'risk'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True, exist_ok=False)
    for name,rows in exports.items():
        r.write_csv(out/name,rows)
        require(sha(out/name)==result['files'][name], 'export digest')
    with (out/'summary.json').open('x', encoding='utf8') as f:
        json.dump(result, f, indent=2, allow_nan=False)
    print(out,sha(out/'summary.json'))
