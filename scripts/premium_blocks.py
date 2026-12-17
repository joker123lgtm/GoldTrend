"""GoldTrend V7.0 N01, 20261215. Paired circular block bootstrap for CAGR gaps."""
from math import exp, expm1, fsum, isfinite, log
from random import Random
from statistics import quantiles


def _sums(series, length):
    """All circular starts, with exactly length observations per block."""
    wrapped = series + series[:length - 1]
    return [fsum(wrapped[i:i + length]) for i in range(len(series))]


def intervals(paths, years, reps=5000, seed=20261215, blocks=(42, 63, 126)):
    """Each path includes its starting equity. Return decimal CAGR differences.

    The two percentile intervals each cover the central 97.5% of draws.
    Block lengths are separate sensitivity checks on the same sample.
    """
    if not isfinite(years) or years <= 0 or type(reps) is not int or reps < 2:
        raise ValueError("Expected positive years and at least two replicates")
    if not {"base", "W", "P"}.issubset(paths):
        raise ValueError("Missing paired equity path")
    n = len(paths["base"]) - 1
    blocks = tuple(blocks)
    if not blocks or any(type(b) is not int or not 1 <= b <= n for b in blocks):
        raise ValueError("Block length outside the sample")

    daily = {}
    for name in ("base", "W", "P"):
        values = paths[name]
        if len(values) != n + 1 or not all(isfinite(v) and v > 0 for v in values):
            raise ValueError(f"Misaligned or invalid equity path: {name}")
        daily[name] = [log(b / a) for a, b in zip(values, values[1:])]
    for name in ("W", "P"):
        daily[name] = [r - base for r, base in zip(daily[name], daily["base"])]

    result = {}
    for b in blocks:
        rng = Random(seed)  # reproducible even when requesting one block length
        count, remainder = divmod(n, b)
        full = {k: _sums(v, b) for k, v in daily.items()}
        tail = {k: _sums(v, remainder) for k, v in daily.items()} if remainder else {}
        draws = {"W": [], "P": []}
        for _ in range(reps):
            starts = [rng.randrange(n) for _ in range(count)]
            last = rng.randrange(n) if remainder else None
            totals = {}
            for k, sums in full.items():
                total = fsum(sums[i] for i in starts)
                if remainder:
                    total += tail[k][last]
                totals[k] = total / years
            # exp(base + gap) - exp(base), retaining precision near zero.
            base_growth = exp(totals["base"])
            for k, sample in draws.items():
                sample.append(base_growth * expm1(totals[k]))
        result[str(b)] = {}
        for k, sample in draws.items():
            cuts = quantiles(sample, n=80, method="inclusive")
            result[str(b)][k] = [cuts[0], cuts[-1]]
    return result
