"""V6.4B, a pure planning function. This module cannot place an order.
Inputs for a CNY 100,000 initial portfolio, AFTER pre-funding primary buy orders.
free: prior cash less the maximum cost of this open's core buys, not today's sales.
prior_nav: previous close equity. limit: pre-open maximum acceptable price.
slot: a scheduled monthly entry session AFTER minimum history is available.
capacity: quantity in fund shares based only on prior completed sessions.
"""
import json
from pathlib import Path
from math import isfinite
RULE=json.loads(Path(__file__).with_name('supplement.json').read_text(encoding='utf-8'))
def plan_cash(*,free,prior_nav,held,pending_exit,slot,limit,capacity,commission,slippage):
    lot=RULE['lot_size']*RULE['lots']
    if not all(isfinite(v) and v>=0 for v in [prior_nav,free,limit,capacity,commission,slippage]) or prior_nav<=0 or held not in (0,lot):
        raise ValueError('Invalid balance, price, fee or position')
    if held:
        if pending_exit or free<RULE['exit_buffer']*prior_nav:
            return (-lot if capacity>=lot else 0),0.,'restore_cash'
        return 0,0.,'hold'
    if not slot or not limit or pending_exit:
        return 0,0.,'wait'
    gross=lot*limit
    need=gross+(max(5.,gross*commission)+gross*slippage)
    if free<need+RULE['entry_buffer']*prior_nav:
        return 0,need,'cash_floor'
    if capacity<lot:
        return 0,need,'capacity_or_lot'
    return lot,need,'submitted'
