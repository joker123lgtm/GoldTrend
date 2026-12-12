"""Score, replay, or operate the three weighted GoldTrend paper accounts."""

import argparse
from datetime import datetime
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "GoldTrend_V5.3"
SELECTION = PROJECT / "modules/strategy_tables/rankings/weighted_20261209"
PAPER = PROJECT / "forward/ranked_paper_20261209"
BUFFERS = PROJECT / "runs/buy_budget_walkforward_20261208/frozen_gap_buffer.json"
BUNDLED_REFERENCE = ROOT / "references/v52"
REFERENCE = BUNDLED_REFERENCE if BUNDLED_REFERENCE.is_dir() else Path("D:/AI/量化/GoldTrend_V5.2_Research")


def main():
    sys.path.insert(0, str(PROJECT))
    from modules.paper import ranked_shadow
    from modules.research import verify_selection
    from modules.strategy_tables import weighted_index

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    scores = sub.add_parser("score-v2", help="Score 106 continuous ledgers from local data")
    scores.add_argument("--data", type=Path, required=True)
    scores.add_argument("--out", type=Path, required=True)
    rank = sub.add_parser("rank")
    rank.add_argument("--workbook", type=Path, required=True)
    rank.add_argument("--out", type=Path, default=SELECTION)
    replay = sub.add_parser("replay")
    replay.add_argument("--out", type=Path, required=True)
    initialize = sub.add_parser("init")
    tick = sub.add_parser("tick")
    daily = sub.add_parser("daily", help="settle the session and refresh the Excel report")
    report = sub.add_parser("report", help="refresh Excel from the committed journal")
    for subparser in (tick, daily):
        subparser.add_argument("--evidence", type=Path, required=True)
    for subparser in (daily, report):
        subparser.add_argument("--node", type=Path, required=True)
        subparser.add_argument("--style-tool", type=Path, required=True)
        subparser.add_argument("--out", type=Path, default=None)
        subparser.add_argument("--preview-dir", type=Path)
    check = sub.add_parser("status")
    sub.add_parser("probe")
    for subparser in (replay, initialize, tick, daily):
        subparser.add_argument("--research", type=Path, default=REFERENCE)
    for subparser in (replay, initialize, daily, report):
        subparser.add_argument("--selection", type=Path, default=SELECTION / "selection.json")
    for subparser in (initialize, tick, check, daily, report):
        subparser.add_argument("--root", type=Path, default=PAPER)
    args = parser.parse_args()
    now = datetime.now(ranked_shadow.CN)
    if args.action == "score-v2":
        from modules.research.v54 import rating
        rating.run(args.data, args.out)
    elif args.action == "rank":
        weighted_index.score(args.workbook, args.out)
    elif args.action == "replay":
        verify_selection.replay(args.selection, args.research.resolve(), BUFFERS, args.out)
    elif args.action == "init":
        ranked_shadow.init(args.root, args.research.resolve(), args.selection, BUFFERS, now)
    elif args.action == "tick":
        ranked_shadow.tick(args.root, args.research.resolve(), ranked_shadow.read(args.evidence), now)
    elif args.action in ("daily", "report"):
        from modules.paper import ranked_report

        if args.action == "daily":
            evidence = ranked_report.reviewed_evidence(args.evidence, now.date())
            ranked_shadow.tick(args.root, args.research.resolve(), evidence, now)
        target = args.out or args.root / "reports" / "GoldTrend_加权前三模拟盘.xlsx"
        ranked_report.export(args.root, args.selection, target, args.node,
                             ROOT / "scripts" / "ranked_workbook.mjs", args.style_tool, args.preview_dir)
    elif args.action == "status":
        ranked_shadow.status(args.root)
    else:
        ranked_shadow.probe()


if __name__ == "__main__":
    main()
