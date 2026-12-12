"""Offline evaluation and export for the reconstructed GoldTrend V2.0 report."""

from pathlib import Path
import sys
import numpy as np
import pandas as pd
import equal_exposure as exp
from modules.research.v54 import continuous as c
from modules.strategy_tables import score_v2 as v


def annual_ledger(base):
    records = []
    capital = pd.Series(float(exp.CAPITAL), index=base.columns)
    for year, returns in base.groupby(base.index.year):
        wealth = (1 + returns).cumprod().mul(capital)
        peak = wealth.cummax().clip(lower=capital, axis=1)
        frame = pd.DataFrame(
            dict(
                year=year,
                partial=year == base.index[-1].year,
                first_session=returns.index[0],
                last_session=returns.index[-1],
                sessions=len(returns),
                opening_equity=capital,
                end_equity=wealth.iloc[-1],
                net_return=wealth.iloc[-1] / capital - 1,
                drawdown_in_year=(wealth / peak - 1).min(),
            )
        )
        records.append(frame.rename_axis("strategy").reset_index())
        capital = wealth.iloc[-1]
    return pd.concat(records, ignore_index=True)


def export(data, out):
    def path(sc):
        frame = pd.read_csv(out / f"returns_{sc}.csv", parse_dates=["date"], index_col="date")
        if not frame.index.equals(c.SESSIONS) or len(frame.columns) != 106:
            raise ValueError("Invalid strategy coverage or sessions")
        return frame

    base = path("base")
    m, w, corr = v.evaluate(base, path("combined_stress"), c.CALENDAR[c.CALENDAR < c.START][-1])
    original = c.universe().set_index("strategy")
    extra = pd.Series(c.EXTRAS, name="name").to_frame()
    extra.index.name = "strategy"
    extra["assets"] = "518880"
    extra.loc[["risk_budget", "budget_fixed", "equal_capital"], "assets"] = "518880 + 513100"
    names = pd.concat([original, extra], verify_integrity=True)
    if set(names.index) != set(m.index):
        raise ValueError("Strategy mismatch")
    details = pd.read_csv(out / "details.csv").set_index(["scenario", "strategy"])
    if not details.index.is_unique or len(details) != 424:
        raise ValueError("Incomplete paths")
    primary = details.loc["base"].loc[m.index]
    for metric in ("cagr", "sharpe", "drawdown"):
        np.testing.assert_allclose(m[metric], primary[metric], rtol=1e-10, atol=1e-12)
    np.testing.assert_allclose(
        m.stress_cagr, details.loc["combined_stress"].loc[m.index, "cagr"], rtol=1e-10, atol=1e-12
    )
    annual = annual_ledger(base)
    np.testing.assert_allclose(
        annual.groupby("strategy").end_equity.last().loc[m.index], primary.end_equity, rtol=1e-10
    )
    m = m.join(names).join(primary.drop(columns=["cagr", "drawdown", "sharpe"])).reset_index()
    first = "rank strategy name grade score full_score rolling_mean rolling_q25 old_rank old_score risk_status retained end_equity net_return cagr drawdown sharpe recovery_days win_12m cvar95 stress_drop stress_cagr".split()
    m = m[first + [k for k in m if k not in first]]
    for name, frame in [("summary", m), ("annual", annual), ("rolling", w)]:
        frame.to_csv(out / f"{name}.csv", encoding="utf-8-sig", index=False)
    corr.to_csv(out / "correlation.csv", index_label="strategy")
    exp.save_json(out / "score_v2.json", v.RULES)
    manifest = dict(
        id="GoldTrend-score-v2-reconstructed",
        source="a7ddd2d",
        opening_capital=exp.CAPITAL,
        start=c.START,
        end="2026-12-11",
        sessions=len(base),
        strategies=len(m),
        distinct_base_paths=len(base.T.drop_duplicates()),
        train_end_exclusive=c.CUTOFF,
        annual_sessions=exp.ANNUAL_SESSIONS,
        paths=len(details),
        scenarios={
            k: dict(commission=x[0], slippage=x[1], signal_lag=x[2]) for k, x in exp.SCENARIOS.items()
        },
        windows=int(w.end.nunique()),
        window_scores=len(w),
        grades=m.grade.value_counts().to_dict(),
        risk_status=m.risk_status.value_counts().to_dict(),
        retained=int(m.retained.sum()),
        data_sha256={p.name: exp.hash_file(p) for p in sorted(data.glob("*_daily_unadjusted.csv"))},
    )
    exp.save_json(out / "manifest.json", manifest)
    print(m.head(4)[["strategy", "score", "cagr", "drawdown", "end_equity"]].to_string(index=False))


def run(data, out):
    c.simulate(data, out)
    export(data, out)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
