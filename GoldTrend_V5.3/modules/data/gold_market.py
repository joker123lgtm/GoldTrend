"""Read raw gold ETF prices and check opening liquidity from a public feed."""

from risk_paper import tencent
from risk_paper_observe import opening_check

from modules.strategies.gold_ma import GOLD


def daily(start, end):
    return tencent(GOLD, start, end)


def opening(date):
    return opening_check(GOLD, date)

