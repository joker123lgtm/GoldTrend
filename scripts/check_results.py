"""Independent integrity checks for the GoldTrend score export."""

from pathlib import Path
import json
import numpy as np
import pandas as pd
import sys

P = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
M = pd.read_csv(P / "summary.csv", index_col="strategy")
W = pd.read_csv(P / "rolling.csv")
D = pd.read_csv(P / "details.csv").set_index(["scenario", "strategy"])
A = pd.read_csv(P / "annual.csv")
rules = json.loads((P / "score_v2.json").read_text())
manifest = json.loads((P / "manifest.json").read_text())


def close(actual, expected):
    np.testing.assert_allclose(actual, expected, atol=2e-10, rtol=1e-11)


if len(M) != 106 or len(W) != 152958 or len(A) != 954 or len(D) != 424:
    raise ValueError("Incomplete result files")
for sc in manifest["scenarios"]:
    r = pd.read_csv(P / f"returns_{sc}.csv", index_col="date")
    if r.shape != (2170, 106) or r.index[0] != "2018-01-02" or r.index[-1] != "2026-12-11":
        raise ValueError("Wrong dates")
    if (
        r.isna().any().any()
        or len(r.T.drop_duplicates()) != 104
        or r.index.has_duplicates
        or not r.index.is_monotonic_increasing
    ):
        raise ValueError("Invalid return panel")
    z = D.loc[sc].loc[r.columns]
    nav = (1 + r).cumprod()
    close(nav.iloc[-1] * 100000, z.end_equity)
    close(nav.iloc[-1] - 1, z.net_return)
    close(nav.iloc[-1] ** (252 / len(r)) - 1, z.cagr)
    close(r.mean() / r.std() * np.sqrt(252), z.sharpe)
    close((nav / nav.cummax().clip(lower=1) - 1).min(), z.drawdown)
    if sc == "base":
        for y in range(2018, 2027):
            annual = A[A.year.eq(y)].set_index("strategy").loc[r.columns]
            close(annual.net_return, M.loc[r.columns, str(y)])
            close(annual.end_equity, nav.loc[nav.index.str.startswith(str(y))].iloc[-1] * 100000)
        close(r.corr(), pd.read_csv(P / "correlation.csv", index_col=0).loc[r.columns, r.columns])
scores = W.pivot(index="strategy", columns="end", values="score")
if scores.shape != (106, 1443) or scores.isna().any().any():
    raise ValueError("Incomplete rolling scores")
close(M.rolling_mean, scores.loc[M.index].mean(axis=1))
close(M.rolling_q25, scores.loc[M.index].quantile(0.25, axis=1))
close(M.score, 0.4 * M.full_score + 0.35 * M.rolling_mean + 0.25 * M.rolling_q25)
close(M.full_score, sum(M[k + "_points"] * v["weight"] for k, v in rules["metrics"].items()))
close(M["rank"], M.score.rank(ascending=False))
expected = {
    "risk_budget": (1, 73.856869, 304450.978135),
    "S25": (2, 71.095921, 313492.175325),
    "S19": (3, 69.588318, 319745.333815),
    "S30": (48, 57.27529, 319423.376445),
    "S18": (97, 44.00606, 273376.726450),
    "S90": (89, 48.138294, 460384.234720),
    "half_up_high": (18, 62.276618, 285101.825215),
}
for code, values in expected.items():
    np.testing.assert_allclose(
        M.loc[code, ["rank", "score", "end_equity"]].astype(float), values, atol=0.00001, rtol=0
    )
print(
    "Verified 424 continuous accounts, 954 annual records, 152958 rolling records and 106 aggregate scores."
)
