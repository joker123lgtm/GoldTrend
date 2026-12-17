"""GoldTrend V7.0 A01, 20261215. Paired circular blocks for allocation comparisons."""
from math import exp, expm1, fsum, isfinite, log
from random import Random
from statistics import quantiles


def _sums(daily, length):
    wrapped = daily + daily[:length - 1]
    return [fsum(wrapped[i:i + length]) for i in range(len(daily))]


def intervals(paths, years, pairs, reps=5000, seed=20261215, blocks=(42, 63, 126)):
    """Return candidate minus reference compound annual returns as decimals.

    Align all paths by session before calling, including initial capital at index
    zero. Each block length is a sensitivity analysis on the same observations.
    Bonferroni covers the supplied comparisons within each block length only.
    """
    if not isfinite(years) or years <= 0 or type(reps) is not int or reps < 2:
        raise ValueError("Expected positive years and at least two replicates")
    pairs = tuple(pairs)
    if not pairs or any(not isinstance(p, (list, tuple)) or len(p) != 2 for p in pairs):
        raise ValueError("Expected candidate and reference pairs")
    if any(not isinstance(k, str) or not k or k not in paths for p in pairs for k in p):
        raise ValueError("Missing strategy name or path")
    comparisons = {a + "-" + b: (a, b) for a, b in pairs}
    if len(comparisons) != len(pairs):
        raise ValueError("Repeated or ambiguous comparison key")

    n = len(paths[pairs[0][0]]) - 1
    blocks = tuple(blocks)
    if not blocks or any(type(b) is not int or not 1 <= b <= n for b in blocks):
        raise ValueError("Block length outside the sample")
    daily = {}
    for k in dict.fromkeys(k for p in pairs for k in p):
        values = paths[k]
        if len(values) != n + 1 or not all(isfinite(v) and v > 0 for v in values):
            raise ValueError(f"Misaligned or invalid equity path: {k}")
        daily[k] = [log(b / a) for a, b in zip(values, values[1:])]

    # Keep small increments precise even when both paths move substantially.
    references = {b: daily[b] for _, b in pairs}
    gaps = {key: [x - y for x, y in zip(daily[a], daily[b])]
            for key, (a, b) in comparisons.items()}
    series = [*references.values(), *gaps.values()]
    results = {}
    for b in blocks:
        rng = Random(seed)
        count, remainder = divmod(n, b)
        full = [_sums(v, b) for v in series]
        tail = [_sums(v, remainder) for v in series] if remainder else []
        draws = {key: [] for key in comparisons}
        for _ in range(reps):
            starts = [rng.randrange(n) for _ in range(count)]
            last = rng.randrange(n) if remainder else None
            totals = []
            for i, sums in enumerate(full):
                value = fsum(sums[j] for j in starts)
                if remainder:
                    value += tail[i][last]
                totals.append(value / years)
            growth = {name: exp(totals[i]) for i, name in enumerate(references)}
            for i, (key, (_, ref)) in enumerate(comparisons.items(), start=len(references)):
                draws[key].append(growth[ref] * expm1(totals[i]))
        results[str(b)] = {}
        for key, sample in draws.items():
            # Each tail has probability 0.05 / (2 * number of comparisons).
            cuts = quantiles(sample, n=40 * len(pairs), method="inclusive")
            results[str(b)][key] = [cuts[0], cuts[-1]]
    return results
