"""Repository commands for GoldTrend research and read-only paper-account checks."""

import argparse
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "GoldTrend_V5.3"
ARCHIVE = PROJECT / "knowledge/20261208-cross-asset"
BUNDLED_REFERENCE = ROOT / "references/v52"
REFERENCE = BUNDLED_REFERENCE if BUNDLED_REFERENCE.is_dir() else Path("D:/AI/量化/GoldTrend_V5.2_Research")
LEGACY = ROOT / "references/legacy"
RUNS = PROJECT / "runs"
PAPER = PROJECT / "forward/risk_paper_20261209"
EXPERIMENTS = PROJECT / "experiments"
ALLOCATION = EXPERIMENTS / "allocation_sweep_20261209.json"
RISK = EXPERIMENTS / "portfolio_risk_balance_20261209.json"

REPLAYS = {
    "etf-strategy": ("etf_strategy_walkforward.py", {
        "registration": EXPERIMENTS / "etf_strategy_20261208.json",
    }),
    "allocation": ("allocation_sweep.py", {
        "registration": ALLOCATION, "prior-run": RUNS / "etf_strategy_20261209",
    }),
    "allocation-continuity": ("allocation_continuity.py", {"registration": ALLOCATION}),
    "arxiv-risk": ("arxiv_risk_momentum.py", {
        "allocation": ALLOCATION, "registration": EXPERIMENTS / "arxiv_risk_momentum_20261209.json",
        "prior-run": RUNS / "allocation_sweep_20261209",
    }),
    "risk-balance": ("portfolio_risk_balance.py", {
        "allocation": ALLOCATION, "registration": RISK, "prior-run": RUNS / "arxiv_risk_momentum_20261209",
    }),
    "risk-sensitivity": ("portfolio_risk_sensitivity.py", {
        "allocation": ALLOCATION, "registration": RISK, "main": RUNS / "portfolio_risk_balance_20261209",
    }),
}


def archive_inputs(archive):
    yield from (archive / "data" / f"{symbol}_daily_unadjusted.csv"
                for symbol in ("518880", "159934", "510300", "513100"))
    yield archive / "quality/confirmed_corporate_actions.csv"
    yield archive / "quality/510300_cash_distributions_vendor_checked.csv"


def require_existing(paths):
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing research inputs:\n  " + "\n  ".join(missing))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def inspect_paper():
    from risk_paper import record_history

    genesis = read_json(PAPER / "genesis.json")
    account, _, as_of, history = record_history(PAPER, genesis)
    return genesis, account, as_of, len(history)


def doctor(research, archive):
    require_existing([research / "518880_daily.csv", research / "research_v52.py",
                      research / "research_v52_strategy_lab.py", *archive_inputs(archive)])
    print(f"Python {sys.version.split()[0]}", flush=True)
    for requirement in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        name, expected = requirement.split("==")
        try:
            installed = version(name)
        except PackageNotFoundError:
            raise ValueError(f"Install {name}=={expected} to reproduce the current environment") from None
        print(f"{name}: {installed} (reference {expected})", flush=True)

    import forward_shadow as shadow
    from equal_exposure import hash_file

    protocol = read_json(PROJECT / "forward_freeze_20261208.json")
    shadow.check_freeze(protocol, research)
    sys.path.insert(0, str(research))
    from research_v52 import load_bars

    bars = load_bars(research / "518880_daily.csv").loc[:protocol["freeze_through"]]
    if shadow.bars_digest(bars) != protocol["frozen_bar_digest"]:
        raise ValueError("A/C market snapshot differs from its freeze")
    print("A/C forward: reference code and frozen market snapshot verified", flush=True)

    if not (PAPER / "genesis.json").is_file():
        print("Independent paper account: local journal is not present", flush=True)
        return
    genesis, _, _, sessions = inspect_paper()
    for item in genesis["pinned"]:
        path = Path(item["path"])
        if hash_file(path) != item["sha256"]:
            raise ValueError(f"Independent paper input differs: {path}")
    print(f"Independent paper account: {len(genesis['pinned'])} pinned inputs and {sessions} journal sessions verified")


def paper_status():
    genesis, account, as_of, sessions = inspect_paper()
    print(genesis["name"])
    if sessions:
        print(f"Last booked session: {as_of} ({sessions} sessions)")
    else:
        print(f"Awaiting first close signal: {genesis['first_allowed_close_signal']}")
    print(f"Equity: CNY {account['total_equity']:,.2f}")
    for symbol, sleeve in account["accounts"].items():
        print(f"{symbol}: {sleeve['shares']:,} shares, cash CNY {sleeve['cash']:,.2f}")
    plan = account.get("next_plan")
    if plan:
        orders = ", ".join(f"{symbol} {row['shares']:+,}" for symbol, row in plan["orders"].items())
        print(f"Unsettled plan from {plan['signal_date']}: {orders}")


def replay(name, research, archive, output):
    if output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")
    entry, options = REPLAYS[name]
    require_existing([*archive_inputs(archive), research / "research_v52.py", research / "518880_daily.csv",
                      PROJECT / entry, *options.values()])
    args = [sys.executable, "-B", str(PROJECT / entry), "--archive", str(archive),
            "--research", str(research), "--out", str(output)]
    for flag, value in options.items():
        args.extend((f"--{flag}", str(value)))
    return subprocess.run(args, cwd=ROOT).returncode


def main():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(PROJECT))
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="List registered replay entry points")
    actions.add_parser("paper-status", help="Read the independent paper account without writing")
    check = actions.add_parser("doctor", help="Check the research inputs and frozen paper protocols")
    run = actions.add_parser("replay", help="Replay a registered experiment into a new directory")
    run.add_argument("name", choices=REPLAYS)
    run.add_argument("--out", type=Path, required=True)
    compare = actions.add_parser("compare-legacy", help="Replay legacy CoreSwing and current gold signals together")
    compare.add_argument("--legacy", type=Path, default=LEGACY)
    compare.add_argument("--out", type=Path, required=True)
    for command in (check, run, compare):
        command.add_argument("--research", type=Path, default=REFERENCE)
    for command in (check, run):
        command.add_argument("--archive", type=Path, default=ARCHIVE)
    args = parser.parse_args()
    try:
        if args.action == "list":
            for name, (script, _) in REPLAYS.items():
                print(f"{name:<22} {script}")
        elif args.action == "paper-status":
            paper_status()
        elif args.action == "doctor":
            doctor(args.research.resolve(), args.archive.resolve())
        elif args.action == "compare-legacy":
            from modules.research.legacy_comparison import run as compare_legacy

            compare_legacy(args.research.resolve(), args.legacy.resolve(),
                           RUNS / "buy_budget_walkforward_20261208/frozen_gap_buffer.json", args.out.resolve())
        else:
            return replay(args.name, args.research.resolve(), args.archive.resolve(), args.out.resolve())
    except (ImportError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
