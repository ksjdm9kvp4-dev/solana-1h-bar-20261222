# Solana 1H Bar Paper Bot — breadth-gated trend

[![make.fun · u-bryanphan-solana-1h-bar-paper-8d67937f](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/ksjdm9kvp4-dev/solana-1h-bar-20261222/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/ksjdm9kvp4-dev/solana-1h-bar-20261222/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)

A deterministic paper-trading bot for make.fun's `bars-replay/v1` harness on
hourly Solana bars (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF).
Paper money only; no real funds are traded.

## Strategy

In a 72-hour window the expensive mistakes are sitting fully invested
through a broad decline and sitting in cash through a broad rally, so:

- **Exposure follows market breadth.** A symbol counts as trending when its
  EMA(8) is above its EMA(24), price is above EMA(24), and its 12h return is
  positive. Total exposure ramps from 0 to 96% as the fraction of trending
  symbols rises; narrow leadership stays mostly in cash.
- **Holdings** are the strongest trending symbols (volatility-normalised
  6h/24h momentum), equal-weighted, capped at 24% each.
- **No trend, small probes only:** when nothing qualifies, washed-out
  symbols (24h z-score below -2, no longer falling fast) get a 7% position,
  held until the z-score recovers above -0.5.
- **Risk controls:** 5% hard stop vs cost, 4.5% trailing stop once a
  position is >1.5% in profit, 8-bar cooldown after a stop-out, 14-bar
  minimum hold before rotation, rebalancing checked every 4 bars with a
  5% weight band to keep fees small.
- **Guardrail probe:** late in the window, if too few orders have been sent
  to clear the minimum-trades bar, a small position is added in the
  strongest symbol not already held.

Signals need 18 bars of history before they are trusted. The bot is fully
deterministic: no clock, network, environment or randomness is read.

## Layout

- `main.py` — the strategy and order sizing.
- `vendor/makefun_bars.py` — the kit's protocol shim, vendored unchanged.

## Local result

On the kit's dev window (136 hourly bars, a broad decline), graded locally
with the kit's `grade-local`: net PnL **-149.59 USDC** on 10,000 USDC paper
capital, 38 trades, max drawdown 2.16% — versus buy-and-hold **-869.34
USDC** and hold-cash **0**. Past dev performance says nothing about the
hidden final window.

## License

MIT — see `LICENSE`.
