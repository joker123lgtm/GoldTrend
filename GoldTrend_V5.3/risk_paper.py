"""Run an append-only local shadow account for the frozen GoldTrend risk strategy."""

import argparse
from datetime import datetime, time, timedelta, timezone
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import etf_strategy_walkforward as etf
import portfolio_risk_balance as risk
import preopen_risk_walkforward as book


CN = timezone(timedelta(hours=8))
ASSETS = (risk.GOLD, risk.NASDAQ)
WEIGHT = 80
CAPITAL = {risk.GOLD: 20_000., risk.NASDAQ: 80_000.}
ANCHOR = "2026-12-08"
FIRST_SIGNAL = "2026-12-09"
TRAIN_START, TRAIN_END = "2015-01-01", "2018-01-01"
LOOKBACK, QUANTILE = 60, .75
HISTORY = ["open", "high", "low", "close", "volume"]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def commit(path, record):
    """Publish a complete file once, even if two processes attempt the same session."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        json.dump(record, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    try:
        if os.name == "nt":
            temp.rename(path)  # Windows rename fails when the destination already exists.
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def tencent(symbol, start, end):
    ticker = f"sh{symbol}"
    query = urlencode({"param": f"{ticker},day,{start},{end},350,"})
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?{query}"
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=16) as response:
        payload = json.load(response)
    if payload.get("code") != 0 or ticker not in payload.get("data", {}):
        raise ValueError(f"Invalid quote response for {symbol}")
    data = payload["data"][ticker]
    if {"hfqday", "qfqday"}.intersection(data) or "day" not in data:
        raise ValueError(f"Raw daily series unavailable for {symbol}")
    rows = {}
    for date, op, close, high, low, volume, *_ in data["day"]:
        if not start <= date <= end:
            continue
        numbers = [float(number) for number in (op, high, low, close, volume)]
        if (not all(math.isfinite(number) and number > 0 for number in numbers)
                or numbers[2] > min(numbers[0], numbers[3]) or numbers[1] < max(numbers[0], numbers[3])):
            raise ValueError(f"Invalid raw prices for {symbol} on {date}")
        if date in rows:
            raise ValueError(f"Duplicate bar for {symbol} on {date}")
        rows[date] = dict(zip(HISTORY, numbers))
    return rows, url


def record_history(root, genesis):
    account, last_hash, last_date, history = genesis, exp.hash_file(root / "genesis.json"), ANCHOR, []
    for path in sorted((root / "sessions").glob("????-??-??.json")):
        day = read(path)
        if path.stem != day["date"] or day["date"] <= last_date or day["previous_sha256"] != last_hash:
            raise ValueError(f"Broken session chain at {path}")
        history.append(day)
        last_date, last_hash, account = day["date"], exp.hash_file(path), day
    return account, last_hash, last_date, history


def inputs(archive, research, history, latest):
    markets, defaults, sources = risk.sweep.load(archive, research, "2026-12-09")
    if not history and not latest:
        return markets, defaults, sources
    import research_v52 as base

    bars_by_asset = {}
    for symbol in ASSETS:
        rows = {day["date"]: day["raw_bars"][symbol] for day in history if day["raw_bars"][symbol] is not None}
        rows.update({date: row for date, by_asset in latest.items() if (row := by_asset[symbol]) is not None})
        extension = pd.DataFrame.from_dict(rows, orient="index").reindex(columns=HISTORY)
        extension.index = pd.to_datetime(extension.index)
        bars_by_asset[symbol] = pd.concat([markets[symbol].bars[HISTORY], extension]).sort_index()
        if bars_by_asset[symbol].index.has_duplicates:
            raise ValueError("A forward bar overlaps the frozen or previously settled history")
    dates = bars_by_asset[risk.GOLD].index
    frozen = base.load_bars(research / "518880_daily.csv").loc[:ANCHOR]
    new_gold = bars_by_asset[risk.GOLD].loc[bars_by_asset[risk.GOLD].index > ANCHOR]
    shared_gold = etf.gold_weights(pd.concat([frozen, new_gold]), base)
    actions = pd.read_csv(archive / "quality/confirmed_corporate_actions.csv", dtype={"symbol": str},
                          parse_dates=["record_or_conversion_date", "first_affected_trade_date"])
    empty = pd.DataFrame()
    for symbol in ASSETS:
        markets[symbol] = etf.Market.load(bars_by_asset[symbol], dates, actions.loc[actions.symbol.eq(symbol)], empty)
        defaults[symbol] = etf.targets_for(symbol, markets[symbol].bars.signal_close, shared_gold, base)
    return markets, defaults, sources


def proposal(markets, defaults, account, threshold, buffers):
    dates = markets[risk.GOLD].calendar
    prices = pd.DataFrame({symbol: markets[symbol].bars.signal_close.reindex(dates, method="ffill") for symbol in ASSETS})
    targets = pd.DataFrame({risk.GOLD: defaults[risk.GOLD]["G"],
                            risk.NASDAQ: defaults[risk.NASDAQ][risk.NASDAQ_BASE].reindex(dates).ffill()})
    forecast = float(risk.risk_forecast(prices, targets, [WEIGHT], LOOKBACK).iloc[-1, 0])
    if not np.isfinite(forecast):
        raise ValueError("Insufficient history to calculate the anchored forecast")
    scale = min(1., threshold / forecast) if forecast else 1.
    fee, slip, _ = exp.SCENARIOS["base"]
    orders = {}
    for symbol in ASSETS:
        sleeve = account[symbol]
        bars = markets[symbol].bars
        target = float(targets[symbol].iloc[-1]) * (scale if symbol == risk.NASDAQ else 1.)
        price = float(bars.close.iloc[-1])
        capacity = int(np.floor(bars.volume.iloc[-exp.ADV_SESSIONS:].mean() * exp.PARTICIPATION)) * exp.LOT
        order = book.plan_order(sleeve["cash"], sleeve["shares"], target, price, capacity, fee, slip)
        limit = None
        if order.signed_shares > 0:
            order, _, limit, _ = budget.reserve_buy(order, sleeve["cash"], fee, slip, buffers[symbol])
        orders[symbol] = {"target": target, "shares": order.signed_shares, "reference_close": price,
                          "reference_date": bars.index[-1].date().isoformat(), "capacity_shares": capacity,
                          "buy_limit": limit}
    return {"signal_date": dates[-1].date().isoformat(), "forecast_annual_volatility": forecast,
            "risk_threshold": threshold, "nasdaq_multiplier": scale, "orders": orders}


def fill(account, proposal, bar, opening_status):
    price = bar["open"] if bar else None
    cash, shares = account["cash"], account["shares"]
    planned = proposal["shares"] if proposal else 0
    status, quantity = "no_order", 0
    fee, slip, _ = exp.SCENARIOS["base"]
    if planned:
        if opening_status != "regular" or price is None:
            status = "opening_" + opening_status if opening_status != "regular" else "missing_bar"
        else:
            order = book.Order(planned, proposal["reference_close"], proposal["capacity_shares"], False)
            status = book.opening_outcome(order, cash, price, fee, slip)
            limit = proposal["buy_limit"]
            if limit is not None and price > limit + 1e-9 and status != "price_limit_no_fill":
                status = "cash_limit_no_fill"
            quantity = planned if status == "proxy_fill" else 0
    fees, slippage = book.charges(quantity, price or 0., fee, slip)
    cash -= quantity * (price or 0.) + fees + slippage
    shares += quantity
    if cash < -1e-6 or shares < 0 or shares % exp.LOT:
        raise RuntimeError("Funded shadow account constraints violated")
    close = bar["close"] if bar else account["mark"]
    return ({"cash": cash, "shares": shares, "mark": close, "equity": cash + shares * close},
            {"status": status, "planned_shares": planned, "filled_shares": quantity,
             "commission": fees, "slippage": slippage, "opening_proxy": price if quantity else None})


def init(archive, research, calibration, root, now):
    if (root / "genesis.json").exists():
        raise FileExistsError(root / "genesis.json")
    markets, defaults, sources = inputs(archive, research, [], {})
    levels = pd.read_csv(calibration).query("weight == 80 and train_end_exclusive == '2018-01-01'")
    threshold = float(levels.risk_limit.item())
    buffers = {symbol: markets[symbol].uplift(TRAIN_START, TRAIN_END) for symbol in ASSETS}
    account = {symbol: {"cash": capital, "shares": 0, "equity": capital,
                        "mark": float(markets[symbol].bars.close.iloc[-1])} for symbol, capital in CAPITAL.items()}
    assert all(markets[symbol].bars.index[-1].strftime("%Y-%m-%d") == ANCHOR for symbol in ASSETS)
    pinned = set(sources) | {calibration, Path(__file__), Path(risk.__file__), Path(etf.__file__), Path(book.__file__),
                            Path(budget.__file__), Path(exp.__file__), Path(risk.sweep.__file__), Path(risk.weekly.__file__)}
    genesis = {"name": "V53-RISK-03-NASDAQ-CAP", "mode": "local_shadow_only", "initialized_cn": now.isoformat(),
               "history_through": ANCHOR, "first_allowed_close_signal": FIRST_SIGNAL,
               "threshold": threshold, "buy_gap_buffers": buffers, "accounts": account, "total_equity": sum(CAPITAL.values()),
               "next_plan": None, "status": "awaiting_first_completed_close",
               "pinned": [{"path": str(path.resolve()), "sha256": exp.hash_file(path)} for path in sorted(pinned)],
               "historical_preview_not_an_order": proposal(markets, defaults, account, threshold, buffers)}
    commit(root / "genesis.json", genesis)
    print(json.dumps({key: value for key, value in genesis.items() if key != "pinned"}, ensure_ascii=False, indent=2))


def tick(archive, research, root, evidence_path, now):
    if now.timetz().replace(tzinfo=None) < time(15, 15):
        raise ValueError("Daily bars may not be finalized before 15:15 China time")
    genesis = read(root / "genesis.json")
    today = now.date().isoformat()
    if today < genesis["first_allowed_close_signal"]:
        raise ValueError("This account cannot process dates before its first allowed close signal")
    previous, previous_hash, last, history = record_history(root, genesis)
    if last >= today:
        print(f"Already committed through {last}")
        return
    for item in genesis["pinned"]:
        if exp.hash_file(Path(item["path"])) != item["sha256"]:
            raise ValueError(f"Frozen input differs: {item['path']}")
    if evidence_path is None:
        raise ValueError("The daily opening-status evidence is required")
    evidence = read(evidence_path)
    if evidence.get("date") != today or evidence.get("new_corporate_actions") is not False:
        raise ValueError("Verify today's venue status and post-freeze corporate actions first")
    opening = evidence["opening"]
    if any(opening[symbol]["status"] not in ("regular", "blocked", "unverified") or
           (opening[symbol]["status"] != "unverified" and not opening[symbol].get("sources")) for symbol in ASSETS):
        raise ValueError("Opening evidence is incomplete")
    since = (pd.Timestamp(last) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    feeds, sources = {}, {}
    for symbol in ASSETS:
        feeds[symbol], sources[symbol] = tencent(symbol, since, today)
    if today not in feeds[risk.GOLD]:
        if evidence.get("exchange_closed") is True and not any(today in feed for feed in feeds.values()):
            print(f"Exchange closed on {today}; no session written")
            return
        raise ValueError("Today's mainland closing bar is unavailable; no change committed")
    if today not in feeds[risk.NASDAQ] and opening[risk.NASDAQ]["status"] != "blocked":
        raise ValueError("Nasdaq ETF closing price missing with no official suspension")
    fresh = {date: {symbol: feeds[symbol].get(date) for symbol in ASSETS} for date in sorted(feeds[risk.GOLD])}
    initial = previous.get("next_plan")
    accounts = previous["accounts"]
    for date, bars in fresh.items():
        ready = date == today
        orders = initial["orders"] if initial is not None and ready else {}
        results = {symbol: fill(accounts[symbol], orders.get(symbol), bars[symbol],
                                opening[symbol]["status"] if ready else "unverified") for symbol in ASSETS}
        accounts = {symbol: result[0] for symbol, result in results.items()}
        next_plan = None
        if ready:
            markets, defaults, _ = inputs(archive, research, history, {date: bars})
            next_plan = proposal(markets, defaults, accounts, genesis["threshold"], genesis["buy_gap_buffers"])
        session = {"date": date, "created_cn": now.isoformat(), "previous_sha256": previous_hash,
                   "raw_bars": bars, "sources": sources, "opening_evidence": evidence if ready else None,
                   "accounts": accounts, "total_equity": sum(row["equity"] for row in accounts.values()),
                   "fills": {symbol: result[1] for symbol, result in results.items()}, "next_plan": next_plan,
                   "status": "planned" if ready else "missed_daily_run_mark_only"}
        path = root / "sessions" / f"{date}.json"
        commit(path, session)
        history.append(session)
        previous_hash, initial = exp.hash_file(path), None
        print(json.dumps(session, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "tick"))
    for flag in ("archive", "research", "root", "calibration", "evidence"):
        parser.add_argument(f"--{flag}", type=Path, required=flag in ("archive", "research", "root"))
    args = parser.parse_args()
    now = datetime.now(CN)
    if args.action == "init":
        if args.calibration is None:
            parser.error("init requires --calibration")
        init(args.archive, args.research, args.calibration, args.root, now)
    else:
        tick(args.archive, args.research, args.root, args.evidence, now)
