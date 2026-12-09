"""Run independent funded books for the three ranked gold strategies."""

from datetime import datetime, time
import json
from pathlib import Path

import pandas as pd

import equal_exposure as exp
import forward_shadow as shadow
from risk_paper import CN, commit, fill, read, record_history

from modules.data import gold_market
from modules.strategies import gold_ma


ANCHOR = "2026-12-08"
FIRST_SIGNAL = "2026-12-09"


def proposal(bars, accounts, buffer, base):
    signals = gold_ma.targets(bars, base)

    class SelectedSignals:
        @staticmethod
        def add_candidates(_):
            return signals

    settings = {"strategies": {key: key for key in accounts}, "buy_gap_buffer": buffer}
    orders = shadow.proposals(bars, accounts, settings, base, SelectedSignals)
    fields = {"planned_shares": "shares", "previous_close": "reference_close", "target_weight": "target",
              "capacity_shares": "capacity_shares", "buy_limit": "buy_limit"}
    return {"signal_date": bars.index[-1].strftime("%Y-%m-%d"),
            "orders": {name: {value: item[key] for key, value in fields.items()} for name, item in orders.items()}}


def init(root, research, selection, buffers, now):
    if (root / "genesis.json").exists():
        raise FileExistsError(root / "genesis.json")
    chosen = read(selection)["selected"]
    codes = [gold_ma.RULES[(row["source"], row["key"])] for row in chosen]
    if len(set(codes)) != 3:
        raise ValueError("The frozen ranking must contain three distinct candidates")
    base = gold_ma.reference(research)
    quote_path = research / "518880_daily.csv"
    bars = base.load_bars(quote_path).loc[:ANCHOR]
    if bars.index[-1].strftime("%Y-%m-%d") != ANCHOR:
        raise ValueError("Missing anchored 518880 close")
    gap = read(buffers)["2022-2023"]["q95_up_gap"]
    accounts = {code: {"cash": float(exp.CAPITAL), "shares": 0, "equity": float(exp.CAPITAL),
                       "mark": float(bars.close.iloc[-1])} for code in codes}
    local = Path(shadow.__file__).parent
    pinned = [selection, buffers, quote_path, Path(base.__file__), Path(__file__), Path(gold_ma.__file__),
              Path(gold_market.__file__), *(local / name for name in ("risk_paper.py", "risk_paper_observe.py",
                "forward_shadow.py", "buy_budget_walkforward.py", "equal_exposure.py", "preopen_risk_walkforward.py",
                "weekly_vol_walkforward.py"))]
    genesis = {"strategy": "weighted_top_three_20261209", "symbol": gold_ma.GOLD, "initialized_cn": now.isoformat(),
               "first_signal_date": FIRST_SIGNAL, "history_through": ANCHOR, "opening_gap_buffer": gap,
               "accounts": accounts, "next_plan": None, "status": "awaiting_first_completed_close",
               "pinned": {str(path.resolve()): exp.hash_file(path) for path in pinned},
               "historical_preview_not_an_order": proposal(bars, accounts, gap, base)}
    commit(root / "genesis.json", genesis)
    print(json.dumps({key: value for key, value in genesis.items() if key != "pinned"}, ensure_ascii=False, indent=2))


def tick(root, research, evidence, now):
    today = now.date().isoformat()
    if now.time() < time(15, 15) or today < FIRST_SIGNAL:
        raise ValueError("Wait for the allowed mainland close before producing a plan")
    genesis = read(root / "genesis.json")
    previous, predecessor, last, history = record_history(root, genesis)
    if last >= today:
        print(f"Already committed through {last}")
        return
    if evidence["date"] != today:
        raise ValueError("Evidence belongs to a different China-session date")
    if evidence["exchange_closed"]:
        print(f"Exchange closed on {today}; no journal entry")
        return
    if evidence["new_corporate_actions"] is not False:
        raise ValueError("Resolve any corporate action since the previous journal entry first")
    for path, expected in genesis["pinned"].items():
        if exp.hash_file(Path(path)) != expected:
            raise ValueError(f"Frozen input differs: {path}")
    opening = gold_market.opening(today)
    if evidence["opening_blocked"] is True:
        opening["status"] = "blocked"
    since = (pd.Timestamp(last) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    quotes, source = gold_market.daily(since, today)
    if today not in quotes:
        raise ValueError("The provider has not supplied today's completed raw bar")
    base = gold_ma.reference(research)
    frozen = base.load_bars(research / "518880_daily.csv").loc[:ANCHOR]
    recent = {record["date"]: record["raw_bar"] for record in history}
    recent.update(quotes)
    appended = pd.DataFrame.from_dict(recent, orient="index")
    appended.index = pd.to_datetime(appended.index)
    bars = pd.concat([frozen, appended]).sort_index()
    accounts, initial = previous["accounts"], previous["next_plan"]
    for date in sorted(quotes):
        ready = date == today
        allowed = initial and ready and initial["signal_date"] == last
        finished = {rule: fill(account, initial["orders"][rule] if allowed else None,
                               quotes[date], opening["status"] if ready else "unverified")
                    for rule, account in accounts.items()}
        accounts = {rule: pair[0] for rule, pair in finished.items()}
        following = proposal(bars, accounts, genesis["opening_gap_buffer"], base) if ready else None
        session = {"date": date, "created_cn": now.isoformat(), "previous_sha256": predecessor,
                   "raw_bar": quotes[date], "source": source, "accounts": accounts,
                   "opening_evidence": {"official": evidence, "minute": opening} if ready else None,
                   "fills": {rule: pair[1] for rule, pair in finished.items()}, "next_plan": following,
                   "status": "planned" if ready else "missed_daily_run_mark_only"}
        path = root / "sessions" / f"{date}.json"
        commit(path, session)
        predecessor, initial = exp.hash_file(path), None
        print(json.dumps(session, ensure_ascii=False, indent=2))


def status(root):
    genesis = read(root / "genesis.json")
    current, _, last, history = record_history(root, genesis)
    print(json.dumps({"status": current["status"], "day": last, "sessions": len(history),
                      "accounts": current["accounts"], "next_plan": current["next_plan"]},
                     ensure_ascii=False, indent=2))


def probe():
    now = datetime.now(CN)
    print(json.dumps({"observed_cn": now.isoformat(), "symbol": gold_ma.GOLD,
                      **gold_market.opening(now.date().isoformat())}, ensure_ascii=False, indent=2))

