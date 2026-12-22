"""V7.0 J01, 20261219. Attribute five-session events after the closing signal."""
from math import fsum, isfinite

from replay_attribution import CAPITAL, SPLIT, SYMBOLS, check, require

HORIZON = 5
GOLD, NAS = SYMBOLS[:2]


def _missing(series, window):
    # Also check the exit day for a position sold entirely at its opening.
    for i, row in enumerate(window):
        for symbol in SYMBOLS:
            key = 'A_q_'+symbol
            if symbol not in (GOLD, NAS) and not (row[key] or (i and window[i-1][key])):
                continue
            quote = series.get(symbol, {}).get(row['day'])
            if not quote or not all(isfinite(x) and x > 0 for x in quote):
                return 'missing_quote '+symbol+' '+row['day']
    return ''


def _event(series, ex, window):
    # Last close includes outstanding dividends. Add only NEW entitlements
    # at this opening. Paying an existing receivable does not change NAV.
    signal, first, *rest = window
    day, opday, end = signal['day'], first['day'], rest[-1]['day']
    nav = signal['A_nav']
    held = {s:signal['A_q_'+s] for s in SYMBOLS if signal['A_q_'+s]}
    dividend = fsum(q*ex.get(opday, {}).get(s, {}).get('amount', 0.)
                    for s,q in held.items())
    if 'A_div' in first:
        check(dividend, first['A_div'], 'opening dividend')
    gaps = {}
    for s,q in held.items():
        new = ex.get(opday, {}).get(s, {}).get('amount', 0.)
        gaps[s] = q*(series[s][opday][0]-series[s][day][1]+new)
    opening = nav + fsum(gaps.values())
    require(isfinite(opening) and opening>0, 'invalid pre-trade NAV')
    if 'A_cash' in signal and 'A_due' in signal:
        check(opening, signal['A_cash']+signal['A_due']+dividend+
              fsum(q*series[s][opday][0] for s,q in held.items()), 'opening NAV')
    # Opening is marked before any order or fee. Closing marks include all
    # simulated costs. Price returns for the two ETFs exclude distributions.
    post = [r['A_nav']/opening-1 for r in window[1:]]
    return dict(day=day, open_day=opday, end=end, close_nav=nav,
                open_nav=opening, end_nav=rest[-1]['A_nav'],
                gap=opening/nav-1, post=post[-1], worst=min(0., *post),
                gold=series[GOLD][end][1]/series[GOLD][opday][0]-1,
                nas=series[NAS][end][1]/series[NAS][opday][0]-1,
                both=GOLD in held and NAS in held,
                gap_gold=gaps.get(GOLD,0.)/nav, gap_nas=gaps.get(NAS,0.)/nav,
                gap_other=fsum(x for s,x in gaps.items() if s not in (GOLD,NAS))/nav)


def audit(data, tables, starts, anchor='2021-12-10'):
    """Return event diagnostics and exclusions for the A leg of one replay.

    Starts are predetermined session closes. Five future closes must be
    available for each included event. No rows are used to generate signals.
    """
    series, ex, _ = data
    initial = dict(day=anchor, A_nav=CAPITAL, A_cash=CAPITAL, A_due=0.)
    initial.update({'A_q_'+s:0 for s in SYMBOLS})
    ledger = [initial, *tables['daily']]
    days = [r['day'] for r in ledger]
    require(days==sorted(set(days)), 'invalid ledger calendar')
    index = {d:i for i,d in enumerate(days)}
    require(not any(anchor<d<=days[-1] and d not in index for d in series[GOLD]),
            'missing session in ledger')
    rows, skipped = [], []
    previous = -HORIZON
    for day in starts:
        require(day in index, 'unknown event date')
        i = index[day]
        require(i-previous>=HORIZON, 'unordered or overlapping events')
        previous = i
        window = ledger[i:i+HORIZON+1]
        if len(window)!=HORIZON+1:
            reason = 'incomplete'
        elif any(r['day']==SPLIT for r in window):
            reason = 'split'
        else:
            reason = _missing(series,window)
        if reason:
            skipped.append(dict(day=day,reason=reason))
            continue
        require(all(isfinite(r['A_nav']) and r['A_nav']>0 for r in window), 'invalid NAV')
        rows.append(_event(series,ex,window))
    return rows, skipped
