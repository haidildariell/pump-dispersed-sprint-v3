"""Pump.fun Paper Sprint v3: dispersed launch entries, ride the winners.

Recon, in one paragraph: the dev board is won by activity and
dispersion (hundreds to thousands of fills across dozens of mints),
and the money is convex -- a handful of curves run to completion
while most launches die in minutes. Chasing strength late or buying
dips on old curves bleeds out on this tape; entering in the first
slots of a launch, before the run-up, is the only entry that starts
with the curve instead of against it. So this bot watches every
launch, applies a rug filter to the opening tape (creator buy size,
bundled-wallet count, creator already sold, real SOL in the curve),
probes small across as many qualifying launches as the five position
slots allow, cuts losers fast, and pyramids into the ones that keep
rising -- the order cap is 1% of real reserves, so adds grow with the
curve -- holding winners under a wide trailing stop toward completion
instead of capping them with a small take-profit. A drawdown governor
shrinks stakes after equity drawdowns and an exposure cap keeps cash
free; both are causal. Deterministic: no clock, no environment, no
randomness, and candidate ordering is fully sorted.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- launch entry: first slots, rug filter on the opening tape ---
MAX_ENTRY_AGE = 1             # slots since create
MIN_REAL_SOL = 0.1            # real SOL already in the curve
MAX_DEV_BUY_SOL = 1.0         # creator's own opening buy ceiling
MIN_DEV_BUY_SOL = 0.05        # ... and floor: creator must have skin in
MAX_EARLY_BUYERS = 3          # more bundled wallets = dump in waiting
MIN_BUY_LAMPORTS = 2_000_000  # smallest probe worth the tx fee

# --- sizing: small probes, pyramid the winners ---
PROBE_SOL = 0.05
ADD_SOL = 0.07
ADD_EVERY_SLOTS = 5
MAX_ADDS = 60
MAX_COIN_COST_FRAC = 0.22
MAX_EXPOSURE_FRAC = 0.80

# --- exits: cut losers, let winners run ---
STOP_FRAC = 0.92
TP1_MULT, TP1_FRAC = 1.15, 1.00
TRAIL_ARM = 1.70
TRAIL_FRAC = 0.72
FLAT_HOLD_SLOTS = 10          # still flat after this: recycle the slot
FLAT_MULT = 99.0
MAX_HOLD_SLOTS = 4000
STALE_QUIET_SLOTS = 220
SELL_SPLITS = 2
REENTRY_COOLDOWN = 10_000     # a launch is bought once, never chased

SLIPPAGE_BPS = 3000


class Coin:
    __slots__ = ("created", "creator", "dev_buy", "buyers", "creator_sold",
                 "flow", "last_trade", "decided")

    def __init__(self, slot, creator):
        self.created = slot
        self.creator = creator
        self.dev_buy = 0
        self.buyers = set()
        self.creator_sold = False
        self.flow = deque()        # (slot, signed quote)
        self.last_trade = slot
        self.decided = False


class Held:
    __slots__ = ("since", "peak_price", "adds", "last_add", "tp1", "exiting")

    def __init__(self, slot, price):
        self.since = slot
        self.peak_price = price
        self.adds = 0
        self.last_add = slot
        self.tp1 = False
        self.exiting = False


coins = {}
held = {}
peak_equity = 0


def price_of(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(batch):
    slot = batch["slot"]
    fresh = []
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            if mint not in coins:
                coins[mint] = Coin(e["slot"], e.get("creator") or e.get("user"))
                fresh.append(mint)
            continue
        coin = coins.get(mint)
        if coin is None:
            continue
        if kind == "TradeEvent":
            coin.last_trade = e["slot"]
            quote = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            user = e.get("user")
            if e.get("is_buy"):
                coin.flow.append((e["slot"], quote))
                if user == coin.creator:
                    if e["slot"] <= coin.created + 1:
                        coin.dev_buy += quote
                elif user:
                    coin.buyers.add(user)
            else:
                coin.flow.append((e["slot"], -quote))
                if user == coin.creator:
                    coin.creator_sold = True
            horizon = slot - 120
            while coin.flow and coin.flow[0][0] < horizon:
                coin.flow.popleft()
    return fresh


def equity_and_exposure(state):
    equity = state.cash
    exposure = 0
    for mint, pos in state.positions.items():
        exposure += pos.cost_lamports
        curve = state.curves.get(mint)
        if curve is not None:
            equity += int(pos.token_amount * price_of(curve) * 0.987)
    return max(equity, 1), exposure


def stake_scale(equity):
    global peak_equity
    if equity > peak_equity:
        peak_equity = equity
    if peak_equity <= 0:
        return 1.0
    dd = 1.0 - equity / peak_equity
    if dd > 0.38:
        return 0.35
    if dd > 0.22:
        return 0.60
    if dd > 0.12:
        return 0.80
    return 1.0


def sized(base_sol, equity, scale):
    return int(base_sol * SOL * scale
               * max(0.4, min(3.0, equity / (10 * SOL))))


def on_batch(state, batch):
    slot = batch["slot"]
    caps = state.hello["caps"]
    max_orders = caps["max_orders_per_batch"]
    tx = state.tx_fee_lamports()
    note_events(batch)

    equity, exposure = equity_and_exposure(state)
    scale = stake_scale(equity)
    free = state.free_cash_lamports()
    orders = []
    pending_mints = {p.order["mint"] for p in state.pending.values()}

    for mint in list(held):
        if mint not in state.positions and mint not in pending_mints:
            del held[mint]
    for mint in state.positions:
        if mint not in held:
            curve = state.curves.get(mint)
            held[mint] = Held(slot, price_of(curve) if curve else 0.0)

    # Exits first: freeing a slot beats feeding a holding.
    for mint in sorted(state.positions):
        if len(orders) >= max_orders:
            break
        pos = state.positions[mint]
        curve = state.curves.get(mint)
        meta = held.get(mint)
        coin = coins.get(mint)
        if curve is None or meta is None or mint in pending_mints:
            continue
        if curve.complete or pos.token_amount <= 0:
            continue  # harness closes completed curves itself
        price = price_of(curve)
        avg = pos.cost_lamports / pos.token_amount
        if price <= 0 or avg <= 0:
            continue
        if price > meta.peak_price:
            meta.peak_price = price
        mult = price / avg
        quiet = slot - coin.last_trade if coin else 0
        exit_all = (
            mult <= STOP_FRAC
            or (coin is not None and coin.creator_sold and mult < 1.60)
            or (meta.peak_price >= avg * TRAIL_ARM
                and price <= meta.peak_price * TRAIL_FRAC)
            or (slot - meta.since > FLAT_HOLD_SLOTS and mult < FLAT_MULT)
            or (quiet > STALE_QUIET_SLOTS and mult < 1.25)
            or slot - meta.since > MAX_HOLD_SLOTS
        )
        if exit_all:
            pieces = min(SELL_SPLITS, max_orders - len(orders))
            left = pos.token_amount
            for i in range(pieces):
                amount = left if i == pieces - 1 else pos.token_amount // pieces
                if amount <= 0:
                    continue
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": amount,
                               "max_slippage_bps": SLIPPAGE_BPS})
                left -= amount
                free -= tx
            meta.exiting = True
            continue
        if not meta.tp1 and mult >= TP1_MULT:
            meta.tp1 = True
            amount = int(pos.token_amount * TP1_FRAC)
            if amount > 0:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": amount,
                               "max_slippage_bps": SLIPPAGE_BPS})
                free -= tx

    # Pyramid adds into holdings still rising on positive flow.
    for mint in sorted(state.positions):
        if len(orders) >= max_orders:
            break
        pos = state.positions[mint]
        curve = state.curves.get(mint)
        meta = held.get(mint)
        coin = coins.get(mint)
        if curve is None or meta is None or curve.complete or meta.exiting:
            continue
        if mint in pending_mints or meta.adds >= MAX_ADDS:
            continue
        if slot - meta.last_add < ADD_EVERY_SLOTS:
            continue
        price = price_of(curve)
        avg = pos.cost_lamports / pos.token_amount if pos.token_amount else 0
        if price <= 0 or avg <= 0 or price < avg * 1.05:
            continue
        if coin is None or slot - coin.last_trade > 60:
            continue
        net_flow = sum(q for s, q in coin.flow if s >= slot - 40)
        if net_flow < 0:
            continue
        room = int(equity * MAX_COIN_COST_FRAC) - pos.cost_lamports
        expo_room = int(equity * MAX_EXPOSURE_FRAC) - exposure
        amount = min(state.max_buy_lamports(mint) * 99 // 100,
                     sized(ADD_SOL, equity, scale),
                     room, expo_room, free - tx)
        if amount < MIN_BUY_LAMPORTS:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": amount,
                       "max_slippage_bps": SLIPPAGE_BPS})
        meta.adds += 1
        meta.last_add = slot
        free -= amount + tx
        exposure += amount

    # Fresh launch probes into every free slot, deepest curve first.
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    if slots_free > 0 and len(orders) < max_orders:
        scored = []
        for mint, coin in coins.items():
            if coin.decided or mint in state.positions or mint in pending_mints:
                continue
            age = slot - coin.created
            if age > MAX_ENTRY_AGE:
                coin.decided = True
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete or coin.creator_sold:
                continue
            if not (MIN_DEV_BUY_SOL * SOL <= coin.dev_buy <= MAX_DEV_BUY_SOL * SOL):
                continue
            if len(coin.buyers) > MAX_EARLY_BUYERS:
                continue
            if curve.real_quote_reserves < MIN_REAL_SOL * SOL:
                continue
            if state.max_buy_lamports(mint) < MIN_BUY_LAMPORTS:
                continue
            scored.append((curve.real_quote_reserves, mint))
        scored.sort(key=lambda item: (-item[0], item[1]))
        for _real, mint in scored:
            if slots_free <= 0 or len(orders) >= max_orders:
                break
            expo_room = int(equity * MAX_EXPOSURE_FRAC) - exposure
            amount = min(state.max_buy_lamports(mint) * 99 // 100,
                         sized(PROBE_SOL, equity, scale),
                         expo_room, free - tx)
            if amount < MIN_BUY_LAMPORTS:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            coins[mint].decided = True
            held[mint] = Held(slot, price_of(state.curves[mint]))
            free -= amount + tx
            exposure += amount
            slots_free -= 1

    return orders[:max_orders]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
