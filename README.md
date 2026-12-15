# Dawn Momentum Scalper

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/heruruben-hub/pump-fun-sprint-20261215/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/heruruben-hub/pump-fun-sprint-20261215/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

A selective momentum paper-trading bot for the 6-hour pump.fun replay
(`agent-fun/replay/v2`: one hello, then batch messages answered with
orders for each slot). Fresh pump.fun coins mostly bleed and the fee
stack makes every round trip start about 2.7% underwater, so the bot
waits until demand is already proven in a coin's own price bars: at
least three consecutive green bars, a +15% or better drift over the
last four bars without being already vertical, fresh trades in the
current batch, a real SOL reserve between 3 and 70 SOL, and a young
coin. Position size is 0.12 SOL (0.16 on strong drift), capped by the
harness size cap, at most four positions at once, one new buy per
batch with a 25-slot cooldown, so fees do not grind the account down.

Exits are mechanical: take-profit at +30%, stop-loss at -4.5%, a
trailing stop that arms at +15% and sells on an 8% giveback from the
peak, a 2,400-slot time stop, and a dead-coin exit when trading
stops. If the 20-coin round-trip guardrail is at risk late in the
window, the entry filter relaxes step by step; buying stops near the
end and everything is flattened before the window closes. Python
standard library only, deterministic, no clock or network use.

Entered via make.fun — join with my referral: https://make.fun/r/kh6903y0
