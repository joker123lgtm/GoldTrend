"""GoldTrend V7.0 Q02, 20261217. Isolated five-year replay batches and order diagnostics."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import io
import json
from pathlib import Path
from statistics import median, stdev
from time import perf_counter

import gold_trend_20261217 as gold
import global_replay_20261217 as base
import replay_attribution as r
from replay_attribution import require, sha

G02 = r.STORE/'gold_trend'/'20261217T042346817068Z'
GHASH = '4270916d227087b268929c7167990bf6af6a12cde13bd7ea477a17f83fd28ef1'
PROTOCOL = r.ROOT/'docs/v70/GoldTrend_V7.0_回放优化与复牌核价登记_20261217.md'
REG = '867dbeacf733151584e37b5ceb35c612b3c76ad424eaef55e504ba1d0b0e259c'
EVENT = '2026-12-01'
FUND = '513100'
METRICS = ('cagr', 'mdd', 'max_underwater', 'cost', 'ending', 'trades')
SCENARIOS = ('normal', 'expensive', 'halt', 'both', 'event', 'event_expensive')


def archive(folder, digest):
    file = folder/'summary.json'
    require(sha(file) == digest, 'summary changed: '+str(folder))
    return json.loads(file.read_bytes())


def verify_inputs(digest, halts):
    require(sha(PROTOCOL) == REG, 'review Q02 protocol')
    prior = archive(G02, GHASH)
    initial = archive(gold.G01, gold.G01HASH)
    require(prior['inputs'] == initial['inputs'] == digest, 'daily inputs')
    require(sha(Path(gold.__file__)) == prior['script'] and
            sha(Path(base.__file__)) == initial['script'], 'strategy changed')
    manifest = base.A01/'manifest.json'
    require(sha(manifest) == initial['archive'] and
            sorted(halts) == json.loads(manifest.read_bytes())['halts'] and EVENT in halts, 'halt days')
    return prior, initial


def csv_digest(rows):
    """Use the exact encoding and line endings of replay_attribution.write_csv."""
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return sha256(out.getvalue().encode('utf-8-sig')).hexdigest()


def validate_tables(tables, folder, prefix, ref):
    require(set(tables) == {'daily', 'orders', 'signals'}, 'incomplete path')
    checked = {}
    for suffix, rows in tables.items():
        name = f'{prefix}_{suffix}.csv'
        digest = csv_digest(rows)
        require(digest == ref['files'][name] == sha(folder/name), 'replay difference: '+name)
        checked[name] = digest
    return checked


class ReplayBatch:
    """Share only a bounded cache of pure statistics. Never reuse plans, holdings or fills."""

    def __init__(self, data, halts):
        self.data = data
        self.halts = frozenset(halts)
        self.days = [d for d in data[0][gold.GOLD] if d >= base.START]
        require(len(self.days) == 1213 and self.days[0] == base.START and
                self.days[-1] == r.END and self.days == sorted(set(self.days)), 'calendar')
        self._sigma = lru_cache(maxsize=1024)(stdev)

    def volatility(self, returns):
        # A day alone is not a cache key: changed prices, splits and alternate funds
        # must produce a miss. Materialize the generator once, without rounding.
        return self._sigma(tuple(returns))

    def cache_info(self):
        return self._sigma.cache_info()._asdict()

    def simulate(self, rule, scenario='normal'):
        require(rule in ('B', 'F', 'S', 'V') and scenario in SCENARIOS, 'unknown path')
        api = base.replay_module()
        original_engine = api.engine

        def engine(stress=False):
            model = original_engine(stress=stress)
            require(model.stdev is stdev, 'changed volatility function')
            model.stdev = self.volatility
            if rule in ('S', 'V'):
                original = model.targets

                def targets(hist, changes, turn):
                    signal = original(hist, changes, turn)
                    return gold.rule_signal(rule, signal, hist)

                model.targets = targets
            return model

        # Only this replay's private module sees this factory. The G01 collector
        # remains responsible for tracing the exact signal used by the order.
        api.engine = engine
        single = scenario in ('event', 'event_expensive')
        blocked = {EVENT} if single else self.halts
        mode = {'event':'halt', 'event_expensive':'both'}.get(scenario, scenario)
        metrics, _, rows, orders, signals = base.simulate(
            api, self.data, blocked, 'F' if rule == 'F' else 'B', mode, self.days)
        if mode in ('halt', 'both'):
            require(all(not z['filled'] for z in orders if z['symbol'] == FUND
                        and z['day'] in blocked), 'blocked order filled')
        daily = [{k:v for k,v in row.items() if k == 'day' or k.startswith('A_')} for row in rows]
        return metrics, dict(daily=daily, orders=orders, signals=signals)


def check_path(rule, scenario, metrics, tables, refs):
    prior, initial = refs
    folder, ref, key = (gold.G01, initial, rule) if rule == 'F' else (G02, prior, gold.GOLD+rule)
    checked = validate_tables(tables, folder, scenario+'_'+key, ref)
    expected = ref['cases'][scenario][key]
    require(all(metrics[k] == expected[k] for k in METRICS), 'metric mismatch')
    return checked


def event_effect(original, shocked):
    """Verify that only the assigned fill is initially affected. Preserve later attempts."""
    orig, new = original['orders'], shocked['orders']
    day_index = next(i for i,z in enumerate(original['daily']) if z['day'] == EVENT)
    require(shocked['daily'][:day_index] == original['daily'][:day_index] and
            shocked['signals'] == original['signals'], 'event altered the past or market inputs')
    def at_event(orders):
        return [z for z in orders if z['symbol'] == FUND and z['day'] == EVENT]
    first, second = at_event(orig), at_event(new)
    require(len(first) == len(second) == 1, 'event order missing')
    before, after = first[0], second[0]
    require(before['requested'] == before['filled'] == after['requested'] != 0 and
            before['open_proxy'] == after['open_proxy'] and after['filled'] == after['cost'] == 0,
            'event fill check')
    def unaffected(items):
        return [z for z in items if z['day'] < EVENT or (z['day'] == EVENT and z['symbol'] != FUND)]
    require(unaffected(orig) == unaffected(new), 'earlier or unrelated orders changed')
    next_fill = next((z for z in new if z['day'] > EVENT and z['symbol'] == FUND and z['filled']), None)
    return dict(would_fill=before['filled'], reference_price=before['open_proxy'],
                blocked=after['filled'], next_fund_fill=next_fill)


def benchmark(data, halts, refs):
    """Alternating old/new, same 3 paths, fresh cache. Time only replay, verify every output."""
    times = {'prior':[], 'batch':[]}
    for i in range(6):
        for kind in (('prior', 'batch') if i % 2 == 0 else ('batch', 'prior')):
            start = perf_counter()
            if kind == 'prior':
                outcomes = {}
                for rule in 'BSV':
                    metrics, _, tables = gold.simulate(data, halts, 'normal', gold.GOLD, rule, None)
                    outcomes[rule] = (metrics, tables)
            else:
                batch = ReplayBatch(data, halts)
                outcomes = {rule:batch.simulate(rule) for rule in 'BSV'}
            elapsed = perf_counter()-start
            for rule, (metrics, tables) in outcomes.items():
                check_path(rule, 'normal', metrics, tables, refs)
            if i:
                times[kind].append(elapsed)
    return dict(seconds=times, median_seconds={k:median(v) for k,v in times.items()},
                cache=batch.cache_info())


def run(timing=False):
    data, _, _, halts, _, digest = gold.p.evidence()
    refs = verify_inputs(digest, halts)
    if timing:
        print(json.dumps(benchmark(data, halts, refs), indent=2))
        return

    batch = ReplayBatch(data, halts)
    checked, cases, impact, paths = {}, {}, {}, {}
    for rule in 'BFSV':
        plain = {}
        for scenario in SCENARIOS:
            metrics, tables = batch.simulate(rule, scenario)
            cases.setdefault(scenario, {})[rule] = {k:metrics[k] for k in (*METRICS, 'unfilled')}
            if scenario in gold.p.SCENARIOS:
                checked.update(check_path(rule, scenario, metrics, tables, refs))
                if scenario in ('normal', 'expensive'):
                    plain[scenario] = tables
            else:
                ref = 'normal' if scenario == 'event' else 'expensive'
                effect = event_effect(plain[ref], tables)
                effect['delta'] = {k:metrics[k]-cases[ref][rule][k] for k in METRICS}
                impact.setdefault(scenario, {})[rule] = effect
                for suffix, rows in tables.items():
                    paths[f'{scenario}_{rule}_{suffix}.csv'] = rows
    require(len(checked) == 48 and len(paths) == 24, 'incomplete regression')
    gaps = {s:{'B-'+rule:records['B']['cagr']-records[rule]['cagr'] for rule in 'FSV'}
            for s, records in cases.items()}
    out = r.STORE/'quality'/'execution'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True, exist_ok=False)
    files = {}
    for name, rows in paths.items():
        r.write_csv(out/name, rows)
        files[name] = sha(out/name)
    result = dict(protocol=REG, script=sha(Path(__file__)), inputs=digest, g01=gold.G01HASH, g02=GHASH,
                  checked=checked, cases=cases, annual_gaps=gaps, event_effect=impact,
                  files=files, cache=batch.cache_info())
    with (out/'summary.json').open('x', encoding='utf8') as f:
        json.dump(result, f, indent=2, allow_nan=False)
    print(out, sha(out/'summary.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark', action='store_true', help='time verified B/S/V replays, no writes')
    run(parser.parse_args().benchmark)
