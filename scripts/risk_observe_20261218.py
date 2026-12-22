"""R03 first paired research plans only. No execution, balances, runner or scheduler I/O."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys

import replay_attribution as replay
from replay_attribution import require, sha
import risk_forecast_20261218 as risk
import risk_witness_inputs_20261218 as inputs

REG = replay.ROOT/'docs/v70/GoldTrend_V7.0_周更波动率独立观察登记_20261218.md'
R04 = replay.STORE/'risk/reopen/20261218T154234562453Z/summary.json'
PINS = {
    REG:'b679f3724a339eaf6e5cb5b791c14cb4ec397620577b66ec48cbe8b8923c672c',
    R04:'559d17e59f49767a8524538b859cb11cb8d8c1f177e4e282e1acfd5db10e9a77',
    Path(risk.__file__):'cf64556ce640734c1a1b72a5645e1bdff9b97011d6dbaeed7fbe4104248c59da',
    Path(inputs.__file__):'00682e1c53334034f847b080a43c465efc71850cb8bb1854023a1b623bd78ede',
    Path(replay.__file__):'04b241bf3f0b7466bafec664135ffb2ba72b1ca3a293e24bc7cda8ce44695281',
}
OUT = replay.STORE/'risk'/'forward'/inputs.NEXT
DEADLINE = datetime.fromisoformat(inputs.NEXT+'T09:15:00+08:00')


def one(source, rule, stress):
    model = replay.engine(stress)
    fees = (.0003,.001) if stress else (.00015,.0002)
    require((model.FEE,model.SLIP)==fees and tuple(model.S)==inputs.SYMBOLS, 'terms')
    state = model.initial()
    require(state['A']['cash']==state['A']['nav']==100000 and not any(state['A']['q'])
            and not state['A']['due'], 'start')
    original = model.targets
    def forecast(hist, changes, turn):
        return risk.forecast(rule, original(hist,changes,turn), hist)
    model.targets = forecast
    plan = model.planned(source['hist'],state,source['changes'],source['turn'],
                         source['events'].get(inputs.NEXT,{}))
    require(plan['source']==inputs.ASOF and plan['signal']['vol_date']==inputs.START
            and plan['signal']['fed_bp']==50 and not plan['ex'], 'unexpected clock')
    # Both research rules use the frozen engine's A leg. Its B leg is unrelated V6.4.
    return dict(initial={k:state[k] for k in ('A','shadow')},
                plan={k:plan[k] for k in ('source','signal','turn','ex','shadow','A',
                                           'limit','up','down','cap')},
                fee=model.FEE, minimum=5, slippage=model.SLIP)


def assemble():
    for path, expected in PINS.items():
        require(sha(path)==expected, 'version mismatch '+path.name)
    require(json.loads(R04.read_bytes())['admissible'] is True,'hold candidate')
    source = inputs.load_inputs()
    require(source['nextday']==inputs.NEXT, 'session')
    plans = {}
    for mode in ('normal','expensive'):
        b,w = (one(source,k,mode=='expensive') for k in 'BW')
        require(b['initial']==w['initial'], 'unequal initial capital')
        plans[mode] = dict(B=b,W=w)
    return dict(version='V7.0 R03 20261218', status='preopen_plans_only',
                deadline=DEADLINE.isoformat(), session=inputs.NEXT,
                script=sha(Path(__file__)), python=sys.version, frozen=replay.FROZEN,
                inputs=source, versions={p.name:v for p,v in PINS.items()}, plans=plans,
                opening_halt=None, used_plan=None, execution=None, completed_sessions=0)


def encode(payload, stamp):
    receipts = payload['inputs']['evidence']['batches']
    last = max(datetime.fromisoformat(x['last_received']) for x in receipts)
    require(stamp.utcoffset()==DEADLINE.utcoffset() and last<=stamp<DEADLINE,'preopen time')
    return json.dumps(dict(payload, recorded_at=stamp.isoformat()),sort_keys=True,
                      ensure_ascii=False,allow_nan=False,indent=2).encode('utf8')


def verify_record(folder, payload):
    file = folder/'pair.json'
    raw = file.read_bytes()
    stamp = datetime.fromisoformat(json.loads(raw)['recorded_at'])
    require(stamp <= datetime.now(inputs.CN) and raw==encode(payload,stamp), 'pair mismatch')
    require((folder/'pair.sha256').read_bytes()==sha256(raw).hexdigest().encode(), 'checksum')
    return sha(file),stamp.isoformat()


def record(folder, payload):
    if not folder.exists():
        raw = encode(payload,datetime.now(inputs.CN))
        folder.mkdir(parents=True,exist_ok=False)
        with (folder/'pair.json').open('xb') as f:
            f.write(raw)
        with (folder/'pair.sha256').open('xb') as f:
            f.write(sha256(raw).hexdigest().encode())
        require(datetime.now(inputs.CN)<DEADLINE,'ineligible late write')
    return verify_record(folder,payload)


if __name__=='__main__':
    print(record(OUT,assemble()))
