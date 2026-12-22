"""K01, 20261218. One pre-specified causal gold filter against B, S and E."""
from datetime import datetime, timezone
from functools import lru_cache
import importlib.util
import json
from pathlib import Path

import replay_batch_20261217 as batch
from replay_attribution import require, sha, ROOT, STORE

PROTOCOL = ROOT / 'docs/v70/GoldTrend_V7.0_黄金卡尔曼趋势探索登记_20261218.md'
PIN = 'a14f663f46946e088284ea515b611642a6d4c7a8438901ddd8b33907b4fc552d'
# Steady-state level / slope innovations. No estimated coefficients.
ALPHA = 2 / 51
BETA = ALPHA / 50
DATES = (('01-29', '03-31'), ('03-31', '06-01'), ('08-28', '11-25'), ('11-25', '12-11'))
ASSETS = (batch.gold.GOLD, batch.gold.OTHER)
PAIRS = tuple((s+'K', s+k) for s in ASSETS for k in 'BSE')


@lru_cache(maxsize=8192)
def slopes(prices):
    """Start the two filters at rest, using only the current planning window."""
    require(len(prices) >= 2, 'insufficient history')
    previous = level = prices[0]
    trend = average = 0.
    for price in prices[1:]:
        prediction = level + trend
        error = price - prediction
        level = prediction + ALPHA * error
        trend += BETA * error
        average += ((price - previous) - average) / 50
        previous = price
    return trend, average


def rule_signal(rule, signal, hist, reference=None):
    if rule in ('B', 'S'):
        return batch.gold.rule_signal(rule, signal, hist, reference)
    require(rule in ('K', 'E'), 'unregistered filter')
    require(270 <= len(hist) <= 340, 'unexpected lookback')
    trend, avg = slopes(tuple(row[2][0] for row in hist))
    vote = float((trend if rule == 'K' else avg) > 0.)
    # Use the existing G02 volatility scaling for a full vote.
    full = batch.gold.rule_signal('V', signal, hist)
    return dict(full, votes=vote, target=[vote * full['target'][0], signal['target'][1]])


def study_module():
    """Load the pinned G02 experiment in a private namespace. No live imports."""
    spec = importlib.util.spec_from_file_location('k01_g02', batch.gold.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.rule_signal = rule_signal
    return module


def run():
    require(sha(PROTOCOL) == PIN, 'check K01 registration')
    data, _, _, halts, _, digest = batch.gold.p.evidence()
    prior, initial = batch.verify_inputs(digest, halts)
    gold = study_module()
    require(sha(gold.PROTOCOL) == gold.REG == prior['protocol'], 'check G02 registration')
    require(sha(Path(gold.blocks.__file__)) == initial['statistics'], 'paired statistics changed')
    require(sha(Path(gold.venue.__file__)) == prior['venue'], 'corporate action logic changed')
    data[0][gold.OTHER], info = gold.venue.load(data[0])
    require(info == prior['alternative'] and len(halts) == 101, 'market data changed')
    cases, paths, delta, events, checked, hashes = {}, {}, {}, {}, {}, {}
    for mode in (*gold.p.SCENARIOS, 'legacy'):
        old = mode == 'legacy'
        case = cases[mode] = {}
        for asset in ASSETS:
            for rule in 'BSEK':
                name = asset + rule
                m, nav, records = gold.simulate(data, halts, 'normal' if old else mode,
                                                asset, rule, None, old)
                case[name] = m
                prefix = mode + '_' + name
                if rule in 'BS':
                    checked.update(batch.validate_tables(records, batch.G02, prefix, prior))
                    require(m == prior['cases'][mode][name], 'G02 metrics changed: ' + prefix)
                else:
                    hashes[prefix] = {k: batch.csv_digest(t) for k,t in records.items()}
                if mode == 'normal':
                    paths[name] = nav
                    equity = {r['day']: r['A_nav'] for r in records['daily']}
                    events[name] = {a+'_'+b: equity['2026-'+b] / equity['2026-'+a] - 1
                                    for a,b in DATES}
        if not old:
            delta[mode] = {x+'-'+y: gold.g.delta(case[x], case[y]) for x,y in PAIRS}
        print(mode, 'reconciled', flush=True)
    require(len(checked) == 60, 'missing benchmark tables')
    legacy = cases['legacy']
    continuity = {x+'-'+y: legacy[x]['continued'] - legacy[y]['continued'] for x,y in PAIRS}
    ci = gold.blocks.intervals(paths, gold.g.YEARS, PAIRS, seed=20261218)
    verdicts = {k: gold.pass_tests(k, delta, continuity, ci) for k in continuity}
    return dict(version='K01', registration=PIN, script=sha(Path(__file__)), inputs=digest,
                g02=batch.GHASH, checked=checked, candidate_tables=hashes, cases=cases,
                delta=delta, events=events, continuity=continuity, ci=ci, verdicts=verdicts)


if __name__ == '__main__':
    result = run()
    folder = STORE / 'kalman' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder.mkdir(parents=True, exist_ok=False)
    with (folder / 'summary.json').open('x', encoding='utf8') as output:
        json.dump(result, output, indent=2, allow_nan=False)
    print(folder, sha(folder / 'summary.json'))
