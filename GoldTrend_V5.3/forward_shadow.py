"""Create a frozen close-to-open plan or settle it on the next observed bar, offline."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import buy_budget_walkforward as budget
import equal_exposure as exp
import preopen_risk_walkforward as preopen


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


def bars_digest(bars):
    canonical = bars.to_csv(date_format="%Y-%m-%d", float_format="%.12g", lineterminator="\n")
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_freeze(protocol, research):
    local = Path(__file__).resolve().parent
    for scope, root in (("local_code", local), ("reference_code", research)):
        for name, expected in protocol[scope].items():
            if exp.hash_file(root / name) != expected:
                raise ValueError(f"Frozen code hash does not match: {name}")


def proposals(bars, accounts, protocol, base, lab):
    targets = lab.add_candidates(bars).iloc[-1]
    last_close = float(bars.close.iloc[-1])
    capacity = int(np.floor(bars.volume.iloc[-exp.ADV_SESSIONS:].mean() * exp.PARTICIPATION)) * exp.LOT
    fee, slip, _ = exp.SCENARIOS["base"]
    rows = {}
    for label, source in protocol["strategies"].items():
        position = accounts[label]
        cash, shares = float(position["cash"]), int(position["shares"])
        weight = float(targets[source])
        if not np.isfinite(weight) or not 0 <= weight <= 1 or not np.isfinite(cash) or cash < 0 or shares < 0 or shares % exp.LOT:
            raise ValueError(f"Invalid position or target for {label}")
        if cash + shares * last_close <= 0:
            raise ValueError(f"Empty shadow account: {label}")
        order = preopen.plan_order(cash, shares, weight, last_close, capacity, fee, slip)
        cash_limit, reserved = None, 0.0
        if order.signed_shares > 0:
            order, _, cash_limit, reserved = budget.reserve_buy(
                order, cash, fee, slip, protocol["buy_gap_buffer"]
            )
        rows[label] = {
            "cash_before": cash, "shares_before": shares, "target_weight": weight,
            "previous_close": last_close, "capacity_shares": capacity,
            "planned_shares": order.signed_shares, "buy_limit": cash_limit,
            "estimated_cash_reservation": reserved,
        }
    return rows


def plan(bars, protocol, digest, base, lab, output, previous):
    date = bars.index[-1].date().isoformat()
    if previous is None:
        if date != protocol["freeze_through"]:
            raise ValueError("The first plan requires the closing snapshot on the frozen date")
        if bars_digest(bars) != protocol["frozen_bar_digest"]:
            raise ValueError("Initial market snapshot does not match the frozen history")
        accounts = {name: {"cash": exp.CAPITAL, "shares": 0} for name in protocol["strategies"]}
        previous_hash = None
    else:
        settled = read_json(previous)
        if (settled["kind"] != "shadow_settlement" or settled["settlement_date"] != date
                or settled["protocol_sha256"] != digest or settled["history_digest"] != bars_digest(bars)):
            raise ValueError("Previous settlement does not match the current closing snapshot and freeze")
        accounts = settled["accounts"]
        previous_hash = exp.hash_file(previous)
    write_new(output, {
        "kind": "shadow_plan", "created_utc": datetime.now(timezone.utc).isoformat(),
        "signal_date": date, "protocol_sha256": digest, "history_digest": bars_digest(bars),
        "previous_settlement_sha256": previous_hash,
        "execution_date_rule": "first observed session after signal_date",
        "orders": proposals(bars, accounts, protocol, base, lab),
    })


def settle(bars, digest, plan_path, output):
    prepared = read_json(plan_path)
    date = pd.Timestamp(prepared["signal_date"])
    remaining = bars.loc[bars.index > date]
    if prepared["kind"] != "shadow_plan" or prepared["protocol_sha256"] != digest:
        raise ValueError("Plan does not match the frozen protocol")
    if len(remaining) != 1 or date not in bars.index:
        raise ValueError("Settlement requires a snapshot through exactly the next observed session")
    if bars_digest(bars.loc[:date]) != prepared["history_digest"]:
        raise ValueError("Previously used history was revised after the order plan")
    bar = remaining.iloc[0]
    opening, closing = float(bar.open), float(bar.close)
    fee, slip, _ = exp.SCENARIOS["base"]
    accounts, fills = {}, {}
    for label, entry in prepared["orders"].items():
        cash, shares = entry["cash_before"], entry["shares_before"]
        order = preopen.Order(entry["planned_shares"], entry["previous_close"], entry["capacity_shares"], False)
        status = preopen.opening_outcome(order, cash, opening, fee, slip)
        if entry["buy_limit"] is not None and opening > entry["buy_limit"] + 1e-9 and status != "price_limit_no_fill":
            status = "cash_limit_no_fill"
        if entry["buy_limit"] is not None and status == "cash_gap_no_fill":
            raise ValueError("The recorded cash limit failed to protect the planned buy")
        qty = order.signed_shares if status == "proxy_fill" else 0
        commission, slippage = preopen.charges(qty, opening, fee, slip)
        cash -= qty * opening + commission + slippage
        shares += qty
        if cash < -1e-6 or shares < 0 or shares % exp.LOT:
            raise ValueError("Invalid shadow account after settlement")
        accounts[label] = {"cash": cash, "shares": shares, "equity": cash + shares * closing}
        fills[label] = {
            "status": status, "planned_shares": order.signed_shares, "filled_shares": qty,
            "commission": commission, "slippage": slippage,
        }
    write_new(output, {
        "kind": "shadow_settlement", "created_utc": datetime.now(timezone.utc).isoformat(),
        "signal_date": prepared["signal_date"],
        "settlement_date": remaining.index[-1].date().isoformat(),
        "protocol_sha256": digest, "plan_sha256": exp.hash_file(plan_path),
        "history_digest": bars_digest(bars), "open_proxy": opening, "close": closing,
        "accounts": accounts, "fills": fills,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "settle"))
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--previous-settlement", type=Path)
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    if args.action == "settle" and (args.plan is None or args.previous_settlement is not None):
        parser.error("settle requires --plan and does not accept --previous-settlement")
    if args.action == "plan" and args.plan is not None:
        parser.error("plan accepts --previous-settlement, not --plan")

    protocol = read_json(args.protocol)
    check_freeze(protocol, args.research)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.research.resolve()))
    import research_v52 as base
    import research_v52_strategy_lab as lab

    bars = base.load_bars(args.csv)
    digest = exp.hash_file(args.protocol)
    if args.action == "plan":
        plan(bars, protocol, digest, base, lab, args.out, args.previous_settlement)
    else:
        settle(bars, digest, args.plan, args.out)
    print(args.out)


if __name__ == "__main__":
    main()
