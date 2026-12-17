"""GoldTrend V7.0 Q02. Compare first positive bars only in the scheduled time slot.

This offline diagnostic appends columns to Q01 rows. It never infers fills, volume
available to one order, or independence from the number of reporting vendors.
"""
from collections import Counter
from datetime import time

SOURCES = ('sina', 'em', 'yf')


def _key(row):
    return row['symbol'], row['day']


def _status(end, price, qty, expected, reference):
    if qty is None or qty == 0:
        return 'missing'
    if not end or type(qty) is not int or qty < 0 or type(price) is not int or price <= 0:
        raise ValueError('invalid positive-volume OHLC input')
    observed = time.fromisoformat(end)
    target = time.fromisoformat(expected)
    if observed.tzinfo is not None or observed.second or observed.microsecond or observed.minute%5:
        raise ValueError('expected local bar end time')
    if observed != target:
        return 'early' if observed < target else 'late'
    return 'match' if price == reference else 'conflict'


def _check(row, hour):
    if type(hour['halt_notice']) is not bool or type(hour['daily_open_ticks']) is not int or hour['daily_open_ticks']<=0:
        raise ValueError('invalid session or reference price')
    reopen = row['symbol'] == '513100' and hour['halt_notice']
    five, sixty = ('10:35', '11:30') if reopen else ('09:35', '10:30')
    price = hour['daily_open_ticks']
    fields = dict(opening_session='reopen' if reopen else 'open',
                  expected_5m_end=five, expected_60m_end=sixty,
                  open_60m=_status(hour['first_slot'], hour['first_open_ticks'],
                                   hour['first_hour_shares'], sixty, price))
    qty = []
    states = []
    for name in SOURCES:
        volume = row[name+'_first_qty']
        state = _status(row[name+'_first_end'], row[name+'_first_open'], volume, five, price)
        fields[name+'_5m'] = state
        states.append(state)
        if state in ('match', 'conflict'):
            qty.append(volume)
    # An early trade contradicts the expected session. A delayed observation
    # cannot veto another vendor's correctly timed quote.
    if 'early' in states:
        result = 'early'
    elif 'conflict' in states:
        result = 'conflict'
    elif qty:
        result = 'match_single' if len(qty) == 1 else 'match_multi'
    else:
        result = 'late' if 'late' in states else 'missing'
    fields.update(open_5m=result, same_slot_sources=len(qty),
                  same_slot_qty_gap=max(qty)-min(qty) if len(qty) >= 2 else None)
    return fields


def _session_stats(rows):
    fields = ('open_5m', 'open_60m', *(s+'_5m' for s in SOURCES))
    return dict(n=len(rows), same_slot=sum(r['same_slot_sources'] > 0 for r in rows),
                qty_comparable=sum(r['same_slot_qty_gap'] is not None for r in rows),
                qty_different=sum(bool(r['same_slot_qty_gap']) for r in rows),
                **{field:dict(Counter(r[field] for r in rows)) for field in fields})


def _counts(rows):
    return dict(n=len(rows), cny=sum(r['notional_ticks'] for r in rows)/1000,
                dates=len({r['day'] for r in rows}), symbol_days=len({_key(r) for r in rows}))


def _order_stats(rows):
    totals = _counts(rows)
    for field in ('open_5m', 'open_60m'):
        totals[field] = {label:_counts([r for r in rows if r[field] == label])
                         for label in sorted({r[field] for r in rows})}
    return totals


def enrich(bars, hours, trades):
    """Add Q02 fields in place and return separate calendar and order counts.

    Inputs are typed Q01 rows, not CSV strings. Monetary totals retain every
    order. Dates and instrument-days are de-duplicated within each group only.
    """
    by_day = {}
    for row in bars:
        key = _key(row)
        if key in by_day or key not in hours or key[1][:4] != '2026':
            raise ValueError('duplicate or unaligned session')
        by_day[key] = _check(row, hours[key])
    if set(by_day) != set(hours):
        raise ValueError('incomplete session calendar')
    for row in bars:
        row.update(by_day[_key(row)])

    outside = dict(opening_session='outside', expected_5m_end='', expected_60m_end='',
                   open_5m='outside', open_60m='outside', same_slot_sources=None,
                   same_slot_qty_gap=None, **{s+'_5m':'outside' for s in SOURCES})
    for trade in trades:
        if trade['day'][:4] == '2026' and _key(trade) not in by_day:
            raise ValueError('order missing from 2026 calendar')
        trade.update(by_day.get(_key(trade), outside))

    sessions = {'all':_session_stats(bars)}
    current = [t for t in trades if t['opening_session'] != 'outside']
    orders = {'all':_order_stats(trades), '2026':_order_stats(current)}
    for name in ('open', 'reopen'):
        sessions[name] = _session_stats([r for r in bars if r['opening_session'] == name])
    for rule in sorted({t['rule'] for t in trades}):
        group = [t for t in trades if t['rule'] == rule]
        orders[rule] = dict(five_years=_order_stats(group),
                            **{'2026':_order_stats([t for t in group if t['opening_session'] != 'outside'])})
        for name in ('open', 'reopen'):
            orders[rule][name] = _order_stats([t for t in group if t['opening_session'] == name])
    return dict(sessions=sessions, orders=orders)
