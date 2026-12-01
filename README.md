# BTC 24-hour race trading bot

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/somanybaby/btc-race-24h-20261201/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/somanybaby/btc-race-24h-20261201/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

Entry for the make.fun bounty [Race a BTC trading bot live for 24 hours](https://make.fun/bounty/btc-race-24h-20261201-1800).

## What it does

`main.py` is a long-only, deterministic trading bot for the
agent-fun/bars-replay/v1 protocol. It reads one JSON batch per minute
(hello, then batch messages carrying the closed bar, fills and account),
and answers each batch with orders. It starts with 1,000 USDC of paper
money and trades cbBTC against the replay's next-open fills.

## Strategy

- **Trend core.** A state machine on the 75-bar return of 1-minute closes:
  go long when it exceeds +120 bps, go flat when it falls below -80 bps,
  hold the state in between. While long, the target position is the full
  equity; the bot walks toward the target in steps of at most $120 per
  bar so its own price impact stays small.
- **Disaster brake.** If the close falls more than 200 bps from the peak
  close since entry, the core exits. If equity ever draws down 18% from
  its peak, new buys halt for the rest of the window.
- **Pullback buys.** While the core is flat, a 15-bar dip deeper than
  70 bps (with the core return still above -60 bps, so not a downtrend)
  triggers a $100 buy, sold when the 15-bar return recovers above
  +15 bps, after 40 bars, or when the core turns down.
- **Trade insurance.** The race requires at least one filled trade. If
  the bot is still tradeless at bar 900, it buys $60 on the first
  non-negative 5-bar return and sells it on strength or near the end.

No network, no wall clock, no randomness: two runs on the same bars
produce byte-identical replies. Python 3.13 standard library only.

## Local verification

Graded with the kit's `grade-local` on the frozen dev window before
submission; the bot clears the dev gate (net PnL above $0 after fees)
with a wide margin and stays profitable at doubled fees.
