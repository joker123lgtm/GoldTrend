"""GoldTrend V7.0 R04: link two primary-fund R01 paths, W minus B, 20261218."""
from math import exp, expm1, fsum, isclose, isfinite, log, log1p

from replay_attribution import CAPITAL, SPLIT, SYMBOLS, check, require

PARTS = ('overnight', 'intraday', 'dividend', 'cost')
KEYS = tuple(s+'_'+part for s in SYMBOLS for part in PARTS)


def _path(series, ex, tables, days):
    """Rebuild per-symbol cash P&L from pre-split fills and post-split quantities."""
    orders = {}
    valid_days = set(days)
    for order in tables['orders']:
        d, s = order['day'], order['symbol']
        require(order['account']=='A' and d in valid_days and s in SYMBOLS and
                (d,s) not in orders, 'mixed, unaligned, or duplicate order')
        require(order['signal_day'] < d and order['filled'] in (0, order['requested']),
                'order timing or quantity')
        orders[d,s] = order

    q = dict.fromkeys(SYMBOLS, 0)
    close = dict.fromkeys(SYMBOLS, 0.)
    cash = nav = CAPITAL
    pending = []
    for row in tables['daily']:
        d = row['day']
        pnl = {}
        for s in SYMBOLS:
            split = d==SPLIT and s=='513100'
            if split:
                require(d not in series[s], 'split-day quote')
                op, end, volume = close[s], close[s], 0
            else:
                require(d in series[s], 'missing primary quote: '+d+' '+s)
                op, end, volume = series[s][d]
            require(min(op,end)>0 and isfinite(op) and isfinite(end), 'invalid quote')
            order = orders.get((d,s))
            qty = fee = 0
            if order:
                check(order['open_proxy'],op,'execution proxy')
                qty, fee = order['filled'], order['cost']
                require((qty!=0 and volume>0 and fee>=0) or (qty==0 and fee==0),
                        'halted fill or invalid fee')
            held = q[s]+qty
            require(held>=0 and row['A_q_'+s]==held*(5 if split else 1), 'inventory: '+d+' '+s)

            dividend = 0.
            if s in ex.get(d,{}):
                event = ex[d][s]
                dividend = q[s]*event['amount']
                require(event['pay']>=d and dividend>=0, 'dividend')
                if dividend:
                    pending.append((event['pay'],dividend))
            parts = (q[s]*(op-close[s]), held*(end-op), dividend, -fee)
            check(fsum(parts),row['A_pnl_'+s], 'P&L: '+d+' '+s)
            pnl.update((s+'_'+key, value) for key,value in zip(PARTS,parts))
            cash -= qty*op+fee
            close[s] = end/5 if split else end
            q[s] = row['A_q_'+s]

        cash += fsum(v for pay,v in pending if pay<=d)
        pending = [(pay,v) for pay,v in pending if pay>d]
        due = fsum(v for _,v in pending)
        check(due,row['A_due'],'unpaid dividends: '+d)
        check(cash,row['A_cash'],'cash: '+d)
        check(fsum(pnl[s+'_dividend'] for s in SYMBOLS),row['A_div'],'accrual: '+d)
        check(-fsum(pnl[s+'_cost'] for s in SYMBOLS),row['A_fee'],'fees: '+d)
        end_value = row['A_nav']
        require(end_value>0 and isfinite(end_value), 'invalid NAV')
        check(cash+due+fsum(q[s]*close[s] for s in SYMBOLS),end_value,'marks: '+d)
        check(fsum(pnl.values()),end_value-nav,'total P&L: '+d)
        yield nav, (end_value-nav)/nav, pnl
        nav = end_value


def _summarize(amounts):
    result = {s:{part:amounts[s+'_'+part] for part in PARTS} for s in SYMBOLS}
    result['total'] = {k:fsum(result[s][k] for s in SYMBOLS) for k in PARTS}
    for x in result.values():
        x['net'] = fsum(x.values())
    return result


def decompose(data, baseline, weekly, years):
    """Return W minus B CAGR and yuan components, plus daily log-return contributions.

    Per day, the divided difference of log1p links each difference in simple
    returns. The divided difference of exp annualizes the sum of the linked
    terms. Both use their continuous limit for equal returns. Overnight covers
    the previous close through the opening proxy, including any trading halt.
    """
    series, ex, _ = data
    days = [t['day'] for t in baseline['daily']]
    require(isfinite(years) and years>0, 'invalid horizon')
    require(days and days==sorted(set(days))==[t['day'] for t in weekly['daily']],
            'unaligned calendar')
    require(days==sorted(d for d in series['518880'] if days[0]<=d<=days[-1]),
            'missing primary session')
    base, test = (_path(series,ex,t,days) for t in (baseline,weekly))
    rows = []
    yuan = dict.fromkeys(KEYS,0.)
    for day,(nb,rb,pb),(nw,rw,pw) in zip(days,base,test,strict=True):
        gap = rw-rb
        linked = log1p(gap/(1+rb))
        factor = linked/gap if gap else 1/(1+rb)
        row = dict(day=day,baseline_return=rb,weekly_return=rw,log_gap=linked)
        for k in KEYS:
            row[k] = factor*(pw[k]/nw-pb[k]/nb)
            yuan[k] += pw[k]-pb[k]
        for part in PARTS:
            row[part] = fsum(row[s+'_'+part] for s in SYMBOLS)
        for s in SYMBOLS:
            row[s+'_net'] = fsum(row[s+'_'+part] for part in PARTS)
        require(isclose(fsum(row[k] for k in PARTS),linked,abs_tol=1e-11,rel_tol=0),
                'daily log contributions: '+day)
        rows.append(row)

    b,w = (t['daily'][-1]['A_nav'] for t in (baseline,weekly))
    total = fsum(x['log_gap'] for x in rows)
    require(isclose(total,log(w/b),abs_tol=1e-11,rel_tol=0),'log gap')
    growth = exp(log(b/CAPITAL)/years)
    scale = growth*(expm1(total/years)/total if total else 1/years)
    annual = _summarize({k:scale*fsum(x[k] for x in rows) for k in KEYS})
    cash = _summarize(yuan)
    gap = (w/CAPITAL)**(1/years)-(b/CAPITAL)**(1/years)
    check(cash['total']['net'],w-b,'terminal difference')
    require(isclose(annual['total']['net'],gap,abs_tol=1e-10,rel_tol=0),'annual difference')
    return dict(annual=annual,yuan=cash,log_gap=total,annual_per_log=scale,
                cagr_gap=gap,ending_gap=w-b),rows
