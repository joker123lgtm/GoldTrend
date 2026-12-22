"""V7.0, 20261219. Ex-post five-session LIFO diagnostics on frozen simulations."""
from collections import defaultdict
from math import fsum, isclose, isfinite

SYMBOLS = ('518880', '513100')
SPLIT = '2022-01-13'
WINDOW = 5


def _summarize(fills, rows):
    return dict(trades=len(fills), cost=fsum(f[2] for f in fills),
                buys=sum(q > 0 for q, _, _ in fills),
                matched_buys=len({(r['symbol'], r['buy_day']) for r in rows}),
                matches=len(rows),
                **{k: fsum(r[k] for r in rows) for k in ('principal', 'gross', 'fees', 'net')})


def audit(tables):
    """Match only A's gold/Nasdaq purchases resold 1–5 trading sessions later.

    Allocate actual simulated costs by filled shares on each side. Pairs exclude
    older inventory, dividends and unfilled orders. This is a price/cost bridge,
    not an estimate of the return attainable by skipping the original purchase.
    """
    days = [r['day'] for r in tables['daily']]
    if not days or days != sorted(set(days)):
        raise ValueError('nonempty, unique, chronological session calendar required')
    index = {day: i for i, day in enumerate(days)}
    fills, seen = {}, set()
    for order in tables['orders']:
        symbol, day = key = order['symbol'], order['day']
        if order['account'] != 'A' or day not in index or key in seen:
            raise ValueError(f'mixed accounts, unaligned or duplicate order: {key}')
        seen.add(key)
        if symbol not in SYMBOLS:
            continue
        qty, price, fee = map(float, (order['filled'], order['open_proxy'], order['cost']))
        if (not qty.is_integer() or not isfinite(price) or not isfinite(fee) or fee < 0
                or (not qty and fee) or (qty and price <= 0)
                or (qty and symbol == '513100' and day == SPLIT)):
            raise ValueError(f'invalid fill: {key}')
        if qty:
            fills[key] = int(qty), price, fee

    rows = []
    used, allocated = defaultdict(int), defaultdict(float)
    for symbol in SYMBOLS:
        stack = []
        for i, day in enumerate(days):
            if symbol == '513100' and day >= SPLIT and stack and stack[-1] < SPLIT:
                stack.clear()
            key = symbol, day
            if key not in fills:
                continue
            qty, price, fee = fills[key]
            if qty > 0:
                stack.append(day)
                continue
            while stack and used[key] < -qty:
                start = stack[-1]
                span = i - index[start]
                if span > WINDOW:
                    stack.clear()
                    break
                buy = symbol, start
                volume, entry, cost = fills[buy]
                shares = min(volume-used[buy], -qty-used[key])
                left, right = cost*shares/volume, fee*shares/(-qty)
                gross = shares*(price-entry)
                rows.append(dict(symbol=symbol, buy_day=start, sell_day=day, sessions=span,
                                 shares=shares, buy_price=entry, sell_price=price,
                                 principal=shares*entry, gross=gross, buy_fee=left,
                                 sell_fee=right, fees=left+right, net=gross-(left+right)))
                for side, charge in ((buy, left), (key, right)):
                    used[side] += shares
                    allocated[side] += charge
                if used[buy] == volume:
                    stack.pop()

    for key, shares in used.items():
        qty, _, fee = fills[key]
        if shares > abs(qty) or not isclose(allocated[key], fee*shares/abs(qty), abs_tol=1e-9):
            raise ValueError(f'inconsistent allocation: {key}')
    summary = {s: _summarize([f for (sym, _), f in fills.items() if sym == s],
                             [r for r in rows if r['symbol'] == s]) for s in SYMBOLS}
    summary['total'] = _summarize(list(fills.values()), rows)
    rows.sort(key=lambda r: (r['sell_day'], r['symbol']))
    return summary, rows
