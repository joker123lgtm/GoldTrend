"""GoldTrend V2.0: retrospective scoring of continuous funded paths."""

import json
from pathlib import Path
import numpy as np
import pandas as pd

RULES_PATH = Path(__file__).resolve().parents[2] / "experiments/score_v2.json"
RULES = json.loads(RULES_PATH.read_text(encoding="utf-8"))
METRICS = RULES["metrics"]
EPS = 1e-12


def points(values, metric):
    knots = np.asarray(METRICS[metric]["knots"])
    direction = 1 if knots[-1] > knots[0] else -1
    ordered = np.asarray(values, dtype=float) * direction
    if ordered.ndim != 2 or ordered.shape[1] < 2 or not np.isfinite(ordered).all():
        raise ValueError(f"Missing peers or non-finite {metric}")
    absolute = np.interp(ordered, direction * knots, RULES["point_scale"])
    ranks = pd.DataFrame(ordered.round(12)).rank(axis=1, method="average").to_numpy()
    relative = 100 * (ranks - 1) / (ordered.shape[1] - 1)
    blend = RULES["blend"]
    return absolute, relative, blend["absolute"] * absolute + blend["relative"] * relative


def drawdown_stats(log_nav, days):
    high = np.maximum.accumulate(log_nav, axis=0)
    below = log_nav < high - EPS
    high_date = np.maximum.accumulate(np.where(below, days[0], days[:, None]), axis=0)
    finished = np.where(below[:-1], days[1:, None] - high_date[:-1], 0)
    ongoing = days[-1] - high_date[-1]
    longest = np.maximum(finished.max(axis=0), ongoing)
    return np.expm1((log_nav - high).min(axis=0)), longest, ongoing


def window_metrics(base, stress, opening):
    dates = base.index.insert(0, pd.Timestamp(opening))
    if (
        not base.index.equals(stress.index)
        or not base.columns.equals(stress.columns)
        or base.columns.has_duplicates
        or not dates.is_monotonic_increasing
        or dates.has_duplicates
    ):
        raise ValueError("Unaligned or duplicate paths")
    r, s = base.to_numpy(dtype=float), stress.to_numpy(dtype=float)
    if any(not np.isfinite(a).all() or (a <= -1).any() for a in (r, s)):
        raise ValueError("Invalid daily return")

    def anchor(years):
        return dates.searchsorted(dates - pd.DateOffset(years=years), side="right") - 1

    def wealth(values):
        return np.vstack([np.zeros(values.shape[1]), np.log1p(values).cumsum(axis=0)])

    nav, stressed = wealth(r), wealth(s)
    days = dates.to_numpy(dtype="datetime64[D]").astype(np.int64)
    trailing = anchor(RULES["rolling_years"])
    ends = np.flatnonzero(trailing >= 0)
    if not len(ends):
        raise ValueError("Insufficient history")
    left = np.r_[0, trailing[ends]]
    right = np.r_[len(r), ends]
    n = right - left
    years = n[:, None] / RULES["annual_sessions"]
    growth = np.expm1((nav[right] - nav[left]) / years)
    stress_growth = np.expm1((stressed[right] - stressed[left]) / years)
    prior = anchor(1)
    positive = (nav - nav[prior.clip(min=0)]) > EPS
    counts = positive.cumsum(axis=0)
    first = prior.searchsorted(left)
    win_rate = (counts[right] - counts[first - 1]) / (right - first + 1)[:, None]
    metrics = dict(
        cagr=growth, stress_cagr=stress_growth, stress_drop=growth - stress_growth, win_12m=win_rate
    )
    for name in ("drawdown", "recovery_days", "ongoing_days", "sharpe", "cvar95"):
        metrics[name] = np.empty(growth.shape)
    for j, (start, stop) in enumerate(zip(left, right)):
        path = slice(start, stop + 1)
        dd, longest, ongoing = drawdown_stats(nav[path], days[path])
        metrics["drawdown"][j] = dd
        metrics["recovery_days"][j] = longest
        metrics["ongoing_days"][j] = ongoing
        sample = r[start:stop]
        sigma = sample.std(axis=0, ddof=1)
        if (sigma <= EPS).any():
            raise ValueError("Undefined Sharpe")
        metrics["sharpe"][j] = sample.mean(axis=0) / sigma * np.sqrt(RULES["annual_sessions"])
        k = (stop - start + 19) // 20
        metrics["cvar95"][j] = np.maximum(0.0, -np.partition(sample, k - 1, axis=0)[:k].mean(axis=0))
    windows = pd.DataFrame(
        dict(
            anchor=dates[left],
            first_session=dates[left + 1],
            end=dates[right],
            sessions=n,
            observations_12m=right - first + 1,
        )
    )
    return metrics, windows


def grade(score):
    return next(label for label, floor in RULES["grades"].items() if score >= floor)


def risk_screen(summary, history_years):
    rules = RULES["risk"]
    flags = pd.DataFrame(
        {
            "drawdown_limit": summary.drawdown < -rules["drawdown_limit"] - EPS,
            "negative_stress": summary.stress_cagr < rules["stress_floor"] - EPS,
            "annual_review": summary.worst_year < -rules["annual_loss_review"] - EPS,
            "short_history": history_years < rules["history_years"],
        },
        index=summary.index,
    )
    flags["risk_status"] = np.select(
        [flags.drawdown_limit | flags.negative_stress, flags.short_history, flags.annual_review],
        ["blocked", "observe", "review"],
        default="pass",
    )
    return flags


def screen_correlations(summary, correlation):
    selected, records = [], []
    for code, row in summary.iterrows():
        closest, magnitude = None, np.nan
        if selected:
            same = correlation.loc[code, selected].abs()
            closest, magnitude = same.idxmax(), same.max()
        keep = row.risk_status == "pass" and (not selected or magnitude < RULES["abs_correlation_limit"])
        if keep:
            selected.append(code)
        records.append((keep, closest, magnitude))
    return pd.DataFrame(
        records, index=summary.index, columns=["retained", "closest_retained", "max_abs_correlation"]
    )


def evaluate(base, stress, opening):
    metrics, windows = window_metrics(base, stress, opening)
    summary = pd.DataFrame({name: values[0] for name, values in metrics.items()}, index=base.columns)
    summary.index.name = "strategy"
    scores = np.zeros_like(metrics["cagr"])
    legacy = np.zeros(base.shape[1])
    for name, spec in METRICS.items():
        absolute, relative, blended = points(metrics[name], name)
        summary[f"{name}_absolute"] = absolute[0]
        summary[f"{name}_relative"] = relative[0]
        summary[f"{name}_points"] = blended[0]
        scores += spec["weight"] * blended
        legacy += RULES["legacy"].get(name, 0) * relative[0]
    summary["old_score"] = legacy.round(10)
    summary["old_rank"] = summary.old_score.rank(ascending=False)
    summary["full_score"] = scores[0]
    summary["rolling_mean"] = scores[1:].mean(axis=0)
    summary["rolling_q25"] = np.quantile(scores[1:], 0.25, axis=0, method="linear")
    summary["score"] = sum(summary[k] * w for k, w in RULES["time_weights"].items()).round(10)
    summary["rank"] = summary.score.rank(ascending=False)
    summary["grade"] = summary.score.map(grade)
    annual = base.add(1).groupby(base.index.year).prod().sub(1).T
    complete = annual.loc[:, annual.columns < base.index[-1].year]
    summary["worst_year"] = complete.min(axis=1)
    summary["worst_year_label"] = complete.idxmin(axis=1)
    summary = summary.join(annual).join(risk_screen(summary, len(complete.columns)))
    summary = summary.sort_values(["rank", "strategy"])
    corr = base.corr()
    if not np.isfinite(corr.to_numpy()).all():
        raise ValueError("Correlations require complete paths")
    summary = summary.join(screen_correlations(summary, corr))
    rows = windows.iloc[1:].loc[windows.index[1:].repeat(base.shape[1])].reset_index(drop=True)
    rows["strategy"] = np.tile(base.columns, len(windows) - 1)
    rows["score"] = scores[1:].ravel()
    for name, values in metrics.items():
        rows[name] = values[1:].ravel()
    return summary, rows, corr
