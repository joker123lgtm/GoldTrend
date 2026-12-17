"""G02 V7.0, 20261217. Frozen gold data, venue-specific lots and corporate action."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

import replay_attribution as r
from replay_attribution import require, check

GOLD, OTHER = '518880','159934'
RECORD, EX = '2025-09-19','2025-09-22'
NUM, DEN = 948126035, 1_000_000_000
RATIO = NUM/DEN
ZERO = {'2023-12-11','2023-12-12','2023-12-18','2023-12-19'}
DASH = '348f6d551cf7c8cc0cf6697b045a7bbf8f5231d705727e7a2b28c4152a57c23c'


def load(series):
    with closing(sqlite3.connect((r.STORE/'goldtrend.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        rows = db.execute("""SELECT t,provider,o,h,l,c,shares FROM quotes WHERE symbol=?
               AND t BETWEEN '2016-01-01' AND ? AND received<=? ORDER BY t,provider""",
               (OTHER,r.END,r.VINTAGE)).fetchall()
        actions = db.execute("""SELECT day,kind,detail,source FROM events WHERE symbol=?
               AND day BETWEEN '2016-01-01' AND ? AND received<=?""",
               (OTHER,r.END,r.VINTAGE)).fetchall()
    require(sha256(json.dumps(rows).encode()).hexdigest()==DASH,'unreviewed data change')
    quotes = {'sina':{},'tencent':{}}
    for d,source,o,h,l,c,v in rows:
        require(d not in quotes[source] and 0<l<=min(o,c)<=max(o,c)<=h and v>=0,'invalid '+d)
        quotes[source][d] = (o,h,l,c,v)
    tx,sina = quotes['tencent'],quotes['sina']
    require(list(tx)==list(series[GOLD]) and all(b[4]>0 for b in tx.values()),'calendar/volume')
    require({t for t,b in sina.items() if b[4]==0}==ZERO,'new zero-volume observations')
    for d,bar in sina.items():
        require(max(abs(a-b) for a,b in zip(tx[d][:4],bar[:4]))<=.000500001,'price conflict '+d)
    require(len(actions)==2 and all((day,kind)==(RECORD,'consolidation')
            for day,kind,_,_ in actions),'review events')
    ratios = {src:float(json.loads(text)['new_units_per_old']) for _,_,text,src in actions}
    require(ratios.get('confirmed_corporate_actions.csv')==RATIO and set(ratios.values())=={RATIO,.9481},
            'issuer/rounded vendor ratio')
    require(sorted(t for t in tx if t>RECORD)[0]==EX,'unexpected ex date')
    alt = {t:(o,c,v) for t,(o,h,l,c,v) in tx.items()}
    return alt,dict(digest=DASH,overlap=len(sina),positive_overlap=len(sina)-len(ZERO),
                    blocked=sorted(ZERO),ratio=RATIO,
                    raw_change=alt[EX][1]/alt[RECORD][1]-1,
                    holder_change=alt[EX][1]*RATIO/alt[RECORD][1]-1)


def units(q):
    """Registrar rounds up once per holder, not to a full round lot."""
    require(type(q) is int and q>=0,'bad holding')
    return (q*NUM+DEN-1)//DEN


def convert(hist,state):
    require(hist[-1][0]==RECORD,'conversion timing')
    old_price = hist[-1][2][0]
    audit = dict(old_price=old_price,new_basis=old_price/RATIO)
    for key in ('A','B','shadow'):
        if key=='shadow':
            f = state[key][0]
            old = f['q']
            f['q'] = units(old)
        else:
            f = state[key]
            old = f['q'][0]
            f['q'][0] = units(old)
        audit[key] = dict(before=old,after=units(old),
                          rounding_mark=(units(old)-old*RATIO)*old_price/RATIO)
    # Only the lookback available to the first post-action plan is transformed.
    # Earlier days already settled in native units. The input series stays immutable.
    for row in hist:
        for idx in (1,2):
            row[idx][0] /= RATIO
        row[3][0] *= RATIO
    return audit


def legal_order(held,qty):
    require(held>=0 and held+qty>=0,'inventory')
    if qty>=0:
        return qty//100*100
    # A reduction consumes either entire lots or all residual shares together.
    if qty%100==0 or (held+qty)%100==0:
        return qty
    return -((-qty)//100*100)


def native_settle(original,state,plan,bar):
    """Isolate retained odd units during the unchanged engine's round-lot check.

    The full portfolio is present for planning. An odd remainder can never fund a buy.
    If a sell releases the remainder, the whole order is charged and filled together.
    """
    _,opens,closes,vol = bar
    remainder = {}
    for key in ('A','B'):
        held = state[key]['q'][0]
        order = plan[key][0]
        require(order==legal_order(held,order),'invalid residual handling')
        releases = order<0 and order%100 and vol[0]>0 and opens[0]>plan['down'][0]+1e-9
        remainder[key] = 0 if releases else held%100
        state[key]['q'][0] -= remainder[key]
    original(state,plan,bar)
    for key,odd in remainder.items():
        state[key]['q'][0] += odd
        state[key]['nav'] += odd*closes[0]
    return state


def install(api,model):
    """Patch isolated replay namespaces only. Both the shadow and real leg use native quotes."""
    api.SYMBOLS = (OTHER,*api.SYMBOLS[1:])
    model.S[0] = OTHER
    planned,settle,reconcile = model.planned,model.settle,api.reconcile
    audit = {}

    def prepare(hist,state,changes,turn,ex=None):
        if hist[-1][0]==RECORD:
            require(not audit,'duplicate conversion')
            audit.update(convert(hist,state))
        result = planned(hist,state,changes,turn,ex)
        # Rounding can only shrink a buy. Never recirculate that spare cash same-open.
        shadow = state['shadow'][0]['q']
        desired = result['shadow'][0]
        order = legal_order(shadow,desired)
        result['shadow'][0] = order
        for key in ('A','B'):
            held = state[key]['q'][0]
            req = result[key][0]
            if req>0 and order<desired:
                req = min(req,max(0,shadow+order-held))
            result[key][0] = legal_order(held,req)
        result['constrained'] = result['B'][:5]!=result['A'][:5]
        return result

    def verify(prev,account,old_close,bar,plan,key,commission,slip):
        if bar[0]==EX:
            item = audit[key]
            require(item['after']==prev[2][0] and plan['source']==RECORD,'conversion state')
            # Keep last pre-conversion market value in the P&L bridge. The tiny rounding
            # gain appears once in next-session P&L and is never credited as cash.
            old_close = old_close.copy()
            if item['after']:
                old_close[0] = item['before']*audit['old_price']/item['after']
            check(old_close[0]*item['after'],item['before']*audit['old_price'],'mark bridge')
        return reconcile(prev,account,old_close,bar,plan,key,commission,slip)

    api.reconcile = verify
    model.planned = prepare
    model.settle = lambda st,pl,bar:native_settle(settle,st,pl,bar)
    return audit
