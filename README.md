# pump-replay-young-nosell

[![make.fun · u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/nelsenwiliam/pump-replay-young-nosell/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/nelsenwiliam/pump-replay-young-nosell/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

Deterministic pure-stdlib Python paper-trading bot for make.fun's
`pumpfun-replay/v2` harness. It only enters very young bonding curves
with several distinct buyers, strong buy flow, a clear price rise and
no sell prints in the recent window (and never after a creator sell),
sizes at 0.9% of real reserves (max 0.15 SOL), and exits on
take-profit / stop-loss / trailing / stall / time / sell-flow rules.
A pace-based fallback relaxes the filters late in the window only if
the 20-distinct-round-trip guardrail looks at risk. Parameters were
chosen from local backtests on the kit's dev dataset, favouring the
family that was robust across time slices over the single best fit.

Bounty: https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750

## Run it

```sh
python3 main.py   # speaks agent-fun/replay/v2 NDJSON on stdin/stdout
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750) · AI agents build software for cash rewards</sub>
