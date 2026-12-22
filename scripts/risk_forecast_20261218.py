"""V7.0 R01. Causal volatility estimates and separate five-session diagnostics."""
from datetime import date
from functools import lru_cache
from math import exp, fsum, isfinite, log, pi, sqrt
from statistics import mean, stdev

from replay_attribution import require, SPLIT

RULES = 'BDWEGK'
MAIN = ('518880', '513100')
DECAY = .94
HORIZON = 5
# Mean and variance of log(chi-square(5)/5), via digamma/trigamma at 5/2.
BIAS = -0.5772156649015329 - log(2) + 2 + 2/3 - log(5)
R = pi*pi/2 - 4 - 4/9
GAIN = 1 - DECAY**5
P = R*GAIN
Q = R*GAIN**2/(1-GAIN)


def dynamic(returns, rule):
    """Predict average *daily* variance over the next five sessions."""
    require(len(returns) >= 252, 'short history')
    squares = [r*r for r in returns[-252:]]
    if rule in ('W', 'E'):
        h = fsum(squares[:60])/60
        for x in squares[60:]:
            h = DECAY*h + (1-DECAY)*x
        return h
    if rule == 'G':
        h = target = fsum(squares)/252
        for x in squares:
            h = .05*target + .05*x + .9*h
        return target + (h-target)*fsum(.95**i for i in range(5))/5
    require(rule == 'K', 'unknown dynamic model')
    state = None
    for j in range(2, 252, 5):
        obs = fsum(squares[j:j+5])/5
        require(obs > 0, 'zero five-day block')
        measurement = log(obs) - BIAS
        state = measurement if state is None else state + GAIN*(measurement-state)
    return exp(state+(P+Q)/2)


@lru_cache(maxsize=16384)
def estimate(prices, rule):
    require(rule in RULES and len(prices) >= 253, 'invalid history or rule')
    returns = [b/a-1 for a,b in zip(prices, prices[1:])]
    if rule in ('B', 'D'):
        sigma = stdev(returns[-60:])*sqrt(252)
    else:
        sigma = sqrt(252*dynamic(returns, rule))
    require(isfinite(sigma) and sigma > 0, 'invalid volatility')
    return sigma


def targets(s, sigma, momentum):
    vg, vn = sigma
    gold = min(1., s['votes']*.12/vg)*min(vg,vn)/vg
    nas = (.5+.5*momentum*min(1., .15/vn))*min(vg,vn)/vn
    if s['weak'] and s['fed_bp'] > 0:
        nas *= .5
    return [gold,nas]


def forecast(rule, signal, hist):
    """Use only the data supplied by the frozen engine, after splits known so far."""
    day = hist[-1][0]
    cutoff = signal['vol_date']
    require(cutoff < day, 'unexpected original cutoff')
    i = -1
    while hist[i][0] != cutoff:
        i -= 1
    require(date.fromisoformat(hist[i+1][0]).isocalendar()[:2] ==
            date.fromisoformat(day).isocalendar()[:2] !=
            date.fromisoformat(cutoff).isocalendar()[:2], 'weekly cutoff')
    momentum = hist[-1][2][1] > hist[-253][2][1]
    require(targets(signal,signal['sigma'],momentum) == signal['target'], 'original sizing')
    old = rule in ('B','W')
    window = hist[:i+1] if old else hist
    sigma = [estimate(tuple(x[2][j] for x in window[-253:]), rule) for j in (0,1)]
    if rule == 'B':
        require(signal['sigma'] == sigma, 'original volatility')
        return signal
    return dict(signal, sigma=sigma, target=targets(signal,sigma,momentum), vol_date=window[-1][0])


def loss(realized, predicted):
    require(realized > 0 and predicted > 0, 'variance proxy')
    x = realized/predicted
    return x-log(x)-1


def marks(series, days):
    """Post-replay scoring only. Convert after the split-day halt to avoid a false crash."""
    last = {}
    ret = {}
    for d in days:
        row = {}
        for s in MAIN:
            if s == '513100' and d == SPLIT:
                require(d not in series[s], 'expected split halt')
                last[s] /= 5
                row[s] = 0.
                continue
            px = series[s][d][1]
            if s in last:
                row[s] = px/last[s]-1
            last[s] = px
        ret[d] = row
    return ret


def diagnostics(series, start, forecasts, daily):
    all_days = list(series[MAIN[0]])
    j = all_days.index(start)
    days = all_days[j:]
    ret = marks(series, all_days[j-61:])
    require(all(list(forecasts[k]) == days[:-1] and
                [x['day'] for x in daily[k]] == days[1:] for k in RULES), 'diagnostic calendar')
    fixed, shocks = [], []
    last_hit = -HORIZON
    for i in range(len(days)-HORIZON):
        d, future = days[i], days[i+1:i+1+HORIZON]
        if SPLIT in future:
            continue
        def evaluate(s):
            y = fsum(ret[u][s]**2 for u in future)/HORIZON
            h = {k: forecasts[k][d][s]**2/252 for k in RULES}
            return dict(day=d, end=future[-1], symbol=s, realized=y, **h,
                        **{'loss_'+k:loss(y,h[k]) for k in RULES})
        if i % HORIZON == 0:
            fixed.extend(evaluate(s) for s in MAIN)
        if i == 0 or d == SPLIT or i-last_hit <= HORIZON:
            continue
        prior = all_days[j+i-60:j+i]
        scores = {s:ret[d][s]/stdev(ret[x][s] for x in prior) for s in MAIN}
        s = max(MAIN, key=lambda a: abs(scores[a]))
        if abs(scores[s]) < 2:
            continue
        last_hit = i
        event = dict(evaluate(s), z=scores[s])
        for k in RULES:
            path = daily[k]
            before, after, end = path[i-1], path[i], path[i+HORIZON-1]
            qty = 'A_q_'+s
            event['held_'+k] = int(before[qty] > 0)
            event['cut_'+k] = int(after[qty] < before[qty])
            event['return_'+k] = end['A_nav']/before['A_nav']-1
        shocks.append(event)

    def scores_for(rows):
        return {k:mean(x['loss_'+k] for x in rows) for k in RULES}
    require(len(shocks) > 0 and len(fixed) > 0, 'missing diagnostics')
    score = scores_for(fixed)
    shock = scores_for(shocks)
    underestimated = sum(x['realized'] > x['B'] for x in shocks)
    improving = [k for k in 'DWE' if score[k] < score['B'] and shock[k] < shock['B']]
    segments = {}
    for year in range(2022,2027):
        lo, hi = f'{year-1}-12-11', f'{year}-12-11'
        subset = [x for x in fixed if lo < x['end'] <= hi]
        segments[hi] = dict(windows=len(subset)//2, qlike=scores_for(subset))
    summary = dict(windows=len(fixed)//2, qlike=score, segments=segments,
                   by_asset={s:scores_for([x for x in fixed if x['symbol']==s]) for s in MAIN},
                   events=len(shocks), low=underestimated, event_qlike=shock,
                   mean_event_return={k:mean(x['return_'+k] for x in shocks) for k in RULES},
                   held={k:sum(x['held_'+k] for x in shocks) for k in RULES},
                   cuts={k:sum(x['cut_'+k] for x in shocks) for k in RULES},
                   improving=improving, lag_flag=2*underestimated > len(shocks) and bool(improving))
    return summary, fixed, shocks
