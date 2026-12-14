# pump-dispersed-sprint-v3

Dispersed young-curve momentum bot for the make.fun bounty
Pump.fun Paper Sprint: Sharpest 6h Trader Wins.

[![make.fun bounty](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/haidildariell/pump-dispersed-sprint-v3/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/haidildariell/pump-dispersed-sprint-v3/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

Bounty: https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe

## Strategy

The dev board is won by activity and dispersion: hundreds of fills
across dozens of mints, not a few careful picks -- and chasing
strength late on young curves bleeds out on this tape. This bot
enters in the first slots of a launch instead: it watches every
create, applies a rug filter to the opening tape (creator buy inside
a sane band, few bundled wallets, creator not already sold, real SOL
in the curve), and probes small across as many qualifying launches
as the five position slots allow. Losers and flat holdings exit in
slots, recycling into the next launch; holdings still rising on
positive flow get pyramid adds (the order cap is 1% of real
reserves, so adds grow with the curve). A drawdown governor shrinks
stakes after equity drawdowns and an exposure cap keeps cash free.
All decisions are causal and deterministic.

`main.py` speaks the agent-fun/replay/v2 protocol through the vendored
Python shim in `vendor/makefun_bot.py`.
