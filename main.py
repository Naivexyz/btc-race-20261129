"""BTC 1-minute scalp bot for make.fun btc-race-4h-20261129-1500.

Speaks agent-fun/bars-replay/v1: the harness sends hello once, then one batch
per closed 1-minute bar, then done. Orders decided on a batch fill at the next
bar's open, so every decision uses only bars already closed.

What the dev window (1440 bars, 2026-11-28 15:00Z-2026-11-29 15:00Z) shows:
  * 1-minute moves are tiny (~5.7 bps std, 31% of bars flat). A full-size round
    trip costs ~43 bps, a $110 leg ~15 bps, so high-frequency scalping bleeds
    fees faster than any short-horizon signal earns: every SMA/EMA/RSI/
    Bollinger/oscillator variant tested lost money after costs.
  * The only reliable profit is the slow drift (+104 bps over the 24 h),
    captured by being long, and the one big dislocation: price fell ~220 bps
    below its trailing high, then rallied +212 bps. Dips revert on this
    window, so tight stop-losses lose money; only a wide catastrophic stop
    is kept.
  * The race window needs >= 20 trades in 240 bars, so the bot also runs a
    filler of minimum-size legs, paced to finish inside the first 200 bars,
    then stops trading and just holds.

Design:
  * Core: buy 30% of equity once, at bar 10, and hold it to the end.
  * Dip tranche: buy another 70% of equity when the close is >= 60 bps below
    the trailing 60-bar high (a real dislocation, not noise), once per run,
    and hold it to the end. This is the asymmetric bet: a dip that reverses
    pays multiples of the round-trip cost; a dip that keeps falling is capped
    by the 400 bps stop. It only fires after the filler is done, so it can
    never starve the filler of weight room and cost the entry its 20 trades.
  * Filler: $110 legs (just above the $100 minimum notional, so the leg's
    quantity stays worth >= $100 after fees and the sell is never rejected
    for below_min_notional). Buys on a mild up-tilt, sells 8 bars later.
    A pace governor forces trades so 21 legs complete inside 200 bars.
    Once 21 filler trades are done the bot stops filler trading entirely.
  * Stop: sell everything only if the close is 400 bps below the core entry
    (a crash, not a normal dip) and the filler is done.
  * No clock, no environment, no randomness: fully deterministic in the bars.
  * Sizing always respects the weight cap (state.weight_room) so a filler
    buy is never rejected for max_weight when the core + dip already fill
    the position.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
CORE_BAR = 10            # bar index at which the core position is bought
CORE_FRAC_BPS = 3000     # core size: 30% of equity
DIP_BPS = 60             # dip tranche: close this far below trailing 60-bar high
DIP_WINDOW = 60          # trailing-high lookback, in bars
DIP_FRAC_BPS = 7000      # dip tranche size: 70% of equity
FILLER_NOTIONAL = 110_000_000   # $110 in quote units (minimum notional is $100)
FILLER_TARGET = 20       # filler trades to complete (race needs >= 20)
FILLER_DEADLINE = 200    # complete the filler trades inside the first 200 bars
FILLER_HOLD = 8          # bars to hold a filler leg before selling it
STOP_BPS = 400           # catastrophic stop: sell all 400 bps below core entry
MAX_SLIP_BPS = 200       # max slippage vs latest close (gaps are ~2 bps)

highs = []               # bar highs seen so far
closes = []              # bar closes seen so far
core_qty = 0             # qty of the core position (latched from its fill)
core_entry = None        # core fill price
dip_qty = 0              # qty of the dip tranche (latched from its fill)
dip_bought = False       # dip tranche bought once per run at most
filler_qty = 0           # qty of the current filler leg (0 when flat)
filler_since = -1        # bar index the current filler leg was bought on
filler_trades = 0        # filler legs completed (counted on fills, not orders)
pending = {}             # client_id -> kind ("core", "dip", "fbuy", "fsell", "csell")


def ret_bps(n):
    """Return of the close over the last n bars, in bps (0 if not enough bars)."""
    if len(closes) <= n:
        return 0
    now = closes[-1]
    old = closes[-1 - n]
    return (now - old) * 10000 // old if old else 0


def trail_high_dd_bps():
    """Drawdown of the latest close below the trailing DIP_WINDOW-bar high, bps."""
    if len(highs) < DIP_WINDOW:
        return 0
    hi = max(highs[-DIP_WINDOW:])
    last = closes[-1]
    return (hi - last) * 10000 // hi if hi else 0


def on_batch(state, batch):
    global core_qty, core_entry, dip_qty, dip_bought
    global filler_qty, filler_since, filler_trades
    for bar in batch["bars"]:
        if bar["symbol"] == SYMBOL:
            highs.append(int(bar["h"]))
            closes.append(int(bar["c"]))
    # Fold in this batch's fills: latch quantities by the client ids we sent.
    for fill in batch["fills"]:
        kind = pending.pop(fill["client_id"], None)
        if fill["status"] != "filled" or kind is None:
            continue
        qty = int(fill["qty"])
        if kind == "core":
            core_qty += qty
            core_entry = int(fill["price"])
        elif kind == "dip":
            dip_qty += qty
            dip_bought = True
        elif kind == "fbuy":
            filler_qty += qty
            filler_trades += 1
            filler_since = state.seq - 1
        elif kind == "fsell":
            filler_qty -= qty
            filler_trades += 1
        elif kind == "csell":
            core_qty = 0
            dip_qty = 0
            filler_qty = 0
    seq = state.seq
    orders = []
    equity = state.equity
    cash = state.cash
    room = state.weight_room(SYMBOL)

    # Core buy: once, early, 50% of equity.
    if core_qty == 0 and "core" not in pending.values() and seq >= CORE_BAR:
        notional = min(CORE_FRAC_BPS * equity // 10000, room, cash)
        if notional >= FILLER_NOTIONAL:
            cid = state.client_id()
            pending[cid] = "core"
            orders.append({"side": "buy", "client_id": cid, "symbol": SYMBOL,
                           "notional_quote_units": notional,
                           "max_slippage_bps": MAX_SLIP_BPS})
            return orders

    # Dip tranche: once, when the close is >= DIP_BPS below the trailing high.
    # Only after the filler is done: the dip may fill the position to 100%,
    # which would leave no weight room for the filler legs the race needs.
    if (not dip_bought and "dip" not in pending.values()
            and filler_trades >= FILLER_TARGET
            and core_qty > 0 and trail_high_dd_bps() >= DIP_BPS):
        notional = min(DIP_FRAC_BPS * equity // 10000, room, cash)
        if notional >= FILLER_NOTIONAL:
            cid = state.client_id()
            pending[cid] = "dip"
            orders.append({"side": "buy", "client_id": cid, "symbol": SYMBOL,
                           "notional_quote_units": notional,
                           "max_slippage_bps": MAX_SLIP_BPS})
            return orders

    # Catastrophic stop: only after the filler is done, sell everything.
    if (core_qty + dip_qty + filler_qty > 0 and filler_trades >= FILLER_TARGET
            and core_entry and closes
            and (closes[-1] - core_entry) * 10000 // core_entry < -STOP_BPS):
        cid = state.client_id()
        pending[cid] = "csell"
        orders.append({"side": "sell", "client_id": cid, "symbol": SYMBOL,
                       "qty": core_qty + dip_qty + filler_qty,
                       "max_slippage_bps": MAX_SLIP_BPS})
        return orders

    # Filler: cheap $110 legs, paced to finish inside the first 200 bars.
    # Never send a leg while one of the same kind is still pending.
    if filler_trades < FILLER_TARGET and seq < FILLER_DEADLINE:
        need = FILLER_TARGET - filler_trades
        bars_left = max(1, FILLER_DEADLINE - seq)
        behind = need * 10 >= bars_left  # need a trade about every 10 bars
        r5 = ret_bps(5)
        if filler_qty == 0 and "fbuy" not in pending.values():
            if cash >= FILLER_NOTIONAL and room >= FILLER_NOTIONAL \
                    and (r5 >= -5 or behind):
                cid = state.client_id()
                pending[cid] = "fbuy"
                orders.append({"side": "buy", "client_id": cid, "symbol": SYMBOL,
                               "notional_quote_units": FILLER_NOTIONAL,
                               "max_slippage_bps": MAX_SLIP_BPS})
        elif filler_qty > 0 and "fsell" not in pending.values():
            if seq - filler_since >= FILLER_HOLD or r5 < -5 or behind:
                cid = state.client_id()
                pending[cid] = "fsell"
                orders.append({"side": "sell", "client_id": cid, "symbol": SYMBOL,
                               "qty": filler_qty,
                               "max_slippage_bps": MAX_SLIP_BPS})
    return orders


makefun_bars.run(on_batch)
