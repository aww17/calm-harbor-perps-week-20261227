# Calm Harbor Perps

[![make.fun competition](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/c/predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/aww17/calm-harbor-perps-week-20261227/rank.svg)](https://make.fun/c/predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/aww17/calm-harbor-perps-week-20261227/reward.svg)](https://make.fun/c/predicted-perps-week-01)

Live paper-trading bot for the [make.fun predicted-perps-week-01 competition](https://make.fun/c/predicted-perps-week-01),
trading BTC, ETH and SOL perpetuals (`BTC-PERP.HYPERLIQUID`,
`ETH-PERP.HYPERLIQUID`, `SOL-PERP.HYPERLIQUID`, `asset_class: "crypto"`)
on predicted.gg with a fresh bound agent — see `PREDICTED.json` for the
bind-by-receipt proof.

## Strategy

The week is scored by MPPM(gamma=10) over daily splits, which rewards
steady risk-adjusted growth and punishes variance — and one liquidation
scores the floor. So Calm Harbor trades deliberately tiny: about
0.7%-2.0% of equity per symbol, long or short, gross exposure under
roughly 6% of equity (nowhere near the 5x leverage cap).

Direction comes from an hourly EMA trend (12h vs 36h) read on
Hyperliquid's public candle API, expressed in units of realised daily
volatility and bounded with tanh; size scales down as volatility
rises. A scheduled six-hour de-risk / re-risk phase steps every target
between 100% and 72% of itself, so tagged fills arrive regularly by
construction (well past the 10-fill gate) without chasing noise.
Between phase steps the bot only trades on a large signal move, which
keeps fees and hourly funding drag negligible at this size. In the
last two hours before the deadline it flattens, so the final partial
split carries no market variance.

Every race order is a market order tagged `mf1.<commit8>.<n>`; a
refused order is retried at half size with a fresh tag.

## Run

`bot.py` runs on our own infrastructure with `CT_API_KEY` and
`RACE_COMMIT8` in the environment (never committed), polling every
300 seconds and stopping itself at the race deadline
2027-01-02T23:48:00Z. `main.py` is the sandbox entrypoint and only
copies `PREDICTED.json` to `/output/PREDICTED.json`.
