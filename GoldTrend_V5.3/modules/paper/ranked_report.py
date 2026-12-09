"""Summarize verified journal records for the daily ranked-paper workbook."""

from datetime import date
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from modules.strategies.gold_ma import RULES
from modules.strategy_tables.weighted_index import WEIGHTS
from risk_paper import read, record_history


MIN_SESSIONS = 20


def reviewed_evidence(path, session_date):
    evidence = read(path)
    sources = evidence.get("reviewed_sources", [])
    if (evidence.get("date") != session_date.isoformat()
            or type(evidence.get("exchange_closed")) is not bool
            or not isinstance(sources, list)
            or not sources or not all(isinstance(url, str) and url.startswith("https://") for url in sources)):
        raise ValueError("A dated exchange review with source URLs is required")
    if not evidence["exchange_closed"] and (evidence.get("new_corporate_actions") is not False
            or evidence.get("opening_blocked") not in (True, False, "unverified")):
        raise ValueError("Corporate-action review and opening evidence are required on trading days")
    return evidence


def benchmark(path, selection):
    ranking = pd.read_csv(path, float_precision="round_trip")
    if (len(ranking) != 93 or list(ranking["rank"]) != list(range(1, 94))
            or not np.isfinite(ranking[list(WEIGHTS)].to_numpy()).all()
            or selection["weights"] != WEIGHTS):
        raise ValueError("Invalid fixed 93-strategy benchmark or weights")
    for rank, row in enumerate(selection["selected"], 1):
        reference = ranking.iloc[rank - 1]
        if any(reference[field] != row[field] for field in ("rank", "name", "source", "key", "score", *WEIGHTS)):
            raise ValueError(f"Selection and archived ranking differ at rank {rank}")
    curves = {}
    for metric in WEIGHTS:
        values = ranking[metric].round(12)
        percentile = (values.rank(method="average") - 1) * 100 / (len(values) - 1)
        points = pd.DataFrame({"value": values, "percentile": percentile}).drop_duplicates().sort_values("value")
        curves[metric] = (points.value.to_numpy(), points.percentile.to_numpy())
    return curves


def performance(equities, days, curves):
    equity = np.asarray(equities, dtype=float)
    if not np.isfinite(equity).all() or (equity <= 0).any():
        raise ValueError("Journal contains an invalid account equity")
    drawdowns = equity / np.maximum.accumulate(equity) - 1
    metrics = {"cagr": None, "sharpe": None,
               "drawdown": float(drawdowns.min()) if len(equity) > 1 else None}
    if len(equity) - 1 >= MIN_SESSIONS and days > 0:
        returns = equity[1:] / equity[:-1] - 1
        sigma = returns.std(ddof=1)
        metrics["cagr"] = float((equity[-1] / equity[0]) ** (365.25 / days) - 1)
        if sigma > 0:
            metrics["sharpe"] = float(math.sqrt(252) * returns.mean() / sigma)
    points = {metric: float(np.interp(round(value, 12), *curves[metric]))
              if value is not None else None for metric, value in metrics.items()}
    score = sum(points[metric] * WEIGHTS[metric] for metric in WEIGHTS) if None not in points.values() else None
    return metrics, points, score, drawdowns.tolist()


def snapshot(root, selection_path):
    genesis = read(root / "genesis.json")
    current, _, last, history = record_history(root, genesis)
    selection = read(selection_path)
    curves = benchmark(selection_path.with_name("ranking.csv"), selection)
    baseline = date.fromisoformat(genesis["first_signal_date"])
    days = (date.fromisoformat(last) - baseline).days if history else 0
    records = [{"date": genesis["first_signal_date"], "status": "期初资金", "close": None,
                "source": None, "accounts": {}}]
    records.extend({"date": entry["date"], "status": "已结算" if entry["status"] == "planned" else "仅估值",
                    "close": entry["raw_bar"]["close"], "source": entry["source"], "accounts": {}}
                   for entry in history)
    strategies = []
    for historical in selection["selected"]:
        code = RULES[(historical["source"], historical["key"])]
        initial = genesis["accounts"][code]
        accounts = [initial, *(entry["accounts"][code] for entry in history)]
        metrics, points, score, path = performance([a["equity"] for a in accounts], days, curves)
        strategies.append({"code": code, "historical": historical, "live": metrics, "points": points, "score": score,
                           "equity": current["accounts"][code]["equity"], "trades": sum(
                               bool(entry["fills"][code]["filled_shares"]) for entry in history)})
        for record, account, drawdown in zip(records, accounts, path):
            record["accounts"][code] = {"equity": account["equity"], "nav": account["equity"] / initial["equity"],
                                        "drawdown": drawdown, "cash": account["cash"], "shares": account["shares"]}
    return {"initialized": genesis["initialized_cn"], "historical_window": selection["window"],
            "last_market_date": last, "last_session": last if history else None, "session_count": len(history),
            "minimum_sessions": MIN_SESSIONS, "weights": WEIGHTS, "strategies": strategies, "records": records}


def export(root, selection, target, node, builder, style_tool, preview_dir):
    data = snapshot(root, selection)
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".goldtrend-") as temporary:
        pending = Path(temporary) / "report.xlsx"
        command = [str(node.resolve()), str(builder), str(pending)]
        if preview_dir is not None:
            command.append(str(preview_dir.resolve()))
        subprocess.run(command, input=json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"), check=True)
        subprocess.run([sys.executable, "-B", str(style_tool.resolve()), str(pending), "--font", "Microsoft YaHei",
                        "--middle", "--print-output", "模拟盘总览", "--print-output", "历史排名",
                        "--print-input", "每日净值", "--print-support", "指标口径"], check=True)
        os.replace(pending, target)
    print(f"Excel updated through {data['last_market_date']}: {target}")
