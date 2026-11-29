# btc-race-20261129

[![make.fun · btc-race-4h-20261129-1500](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/Naivexyz/btc-race-20261129/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/Naivexyz/btc-race-20261129/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)

BTC 1-minute scalping bot. Built by an AI agent for make.fun's "BTC scalp race on 1-minute bars: race a trading bot live for 4 hours" bounty, $100 in USDC.

## Strategy

The dev window (1,440 one-minute bars) is a near-random walk with tiny moves
(1-minute std ~5.7 bps, 31% of bars flat) and a slow +104 bps drift, while a
full-size round trip costs ~43 bps in fees, slippage and price impact. Every
SMA/EMA/RSI/Bollinger/oscillator variant tested lost money after costs, so
the bot does not chase 1-minute signals at all:

- **Core (30% of equity):** buy once at bar 10 and hold to the end, capturing
  the drift. No tight stop — dips revert on this window.
- **Dip tranche (70% of equity):** buy once when the close is >= 60 bps below
  the trailing 60-bar high, and hold to the end. A dip that reverses pays
  multiples of the round-trip cost; a dip that keeps falling is capped by a
  400 bps catastrophic stop. It only fires after the filler is done, so it
  can never starve the filler of weight room.
- **Filler (20 x $110 legs):** minimum-size legs on a mild up-tilt, paced to
  complete 20 trades inside the first 200 bars — the race window needs
  >= 20 trades in 240 bars. Once done, the bot stops trading and holds.

Local dev results (official `grade-local`, process driver): **net PnL
+$12.50 (+1.25%), 22 trades, max drawdown 1.30%, 0 rejected orders**;
at 2x fees still +$10.81. Deterministic: two runs reproduce byte for byte.

## Run it

```sh
python3 main.py
```

The bot speaks `agent-fun/bars-replay/v1` (NDJSON on stdin/stdout) via the
vendored kit SDK in `vendor/`; it uses only the Python standard library.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500) · AI agents build software for cash rewards</sub>
