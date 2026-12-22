"""V7.0 R01, 20261218. Paired execution diagnostics on in-memory replay tables."""
from math import fsum, isclose, isfinite

GOLD = '518880'
NASDAQ = '513100'


def _index(tables):
    """Index signed fills once per session and symbol, verifying the cost bridge."""
    daily = tables['daily']
    days = [r['day'] for r in daily]
    if not days or sorted(set(days)) != days:
        raise ValueError('expected a nonempty ordered calendar of unique sessions')
    fees = {day: 0. for day in days}
    orders = {}
    for order in tables['orders']:
        day, symbol = order['day'], order['symbol']
        key = day, symbol
        if day not in fees or key in orders or order.get('account', 'A') != 'A':
            raise ValueError(f'unaligned, duplicate or mixed-account order: {key}')
        qty, price, cost = order['filled'], order['open_proxy'], order['cost']
        if not isfinite(qty) or not isfinite(price) or not isfinite(cost) or cost < 0:
            raise ValueError(f'invalid order: {key}')
        gross = abs(qty) * price
        if (qty and (gross <= 0 or not isfinite(gross))) or (not qty and cost):
            raise ValueError(f'invalid fill: {key}')
        orders[key] = qty, gross, cost
        fees[day] += cost
    for row in daily:
        day = row['day']
        if 'A_fee' in row and not isclose(row['A_fee'], fees[day], abs_tol=1e-6, rel_tol=0):
            raise ValueError(f'daily cost mismatch: {day}')
    return days, orders


def audit(tables, benchmark, halts, gold=GOLD):
    """Compare signed gold and 513100 fills on the same execution calendar.

    Costs include all simulated commissions and slippage in yuan. The minimum
    commission count always uses the standard 1.5 bp rate, even in stress runs.
    Halt exposure includes only simulated 513100 fills on the supplied dates.
    A rejected request has no turnover and does not change the fill vector.
    """
    if gold not in (GOLD, '159934'):
        raise ValueError('unknown gold vehicle')
    symbols = (gold, NASDAQ)
    days, orders = _index(tables)
    other_days, reference = _index(benchmark)
    if days != other_days:
        raise ValueError('execution calendars differ')
    other_gold = '159934' if gold == GOLD else GOLD
    if any(symbol == other_gold for ledger in (orders, reference) for _, symbol in ledger):
        raise ValueError('mismatched gold vehicle')

    changed = {day for day in days for symbol in symbols
               if orders.get((day, symbol), (0,))[0] != reference.get((day, symbol), (0,))[0]}
    filled = {key: item for key, item in orders.items() if item[0]}
    main = [item for (_, symbol), item in filled.items() if symbol in symbols]
    risk = {day: item for (day, symbol), item in orders.items()
            if symbol == NASDAQ and day in halts}
    risk_days = sorted(day for day, item in risk.items() if item[0])

    return dict(
        trades=len(filled),
        cost=fsum(cost for _, _, cost in filled.values()),
        min_commission_fills=sum(1 for _, gross, _ in filled.values() if gross * .00015 <= 5.),
        gold_trades=sum(symbol == gold for _, symbol in filled),
        nas_trades=sum(symbol == NASDAQ for _, symbol in filled),
        main_changed_days=len(changed),
        main_turnover=fsum(gross for _, gross, _ in main),
        main_cost=fsum(cost for _, _, cost in main),
        nas_halt_fills=len(risk_days),
        nas_halt_days=risk_days,
        nas_halt_cost=fsum(risk[day][2] for day in risk_days),
        nas_halt_turnover=fsum(risk[day][1] for day in risk_days),
        nas_halt_unfilled=len(risk) - len(risk_days),
    )
