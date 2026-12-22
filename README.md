# Arus Tenang Capital — steady NYSE basket for MPPM gamma 10

[![make.fun competition](https://make.fun/badge/predicted-stocks-race-01.svg)](https://make.fun)
[![rank](https://make.fun/badge/predicted-stocks-race-01/Rahullpc/predicted-stocks-race-01/rank.svg)](https://make.fun)
[![reward](https://make.fun/badge/predicted-stocks-race-01/Rahullpc/predicted-stocks-race-01/reward.svg)](https://make.fun)

[make.fun](https://make.fun) — bounty page:
https://make.fun/bounty/predicted-stocks-race-01

A live US equities paper-trading bot on
[predicted.gg](https://predicted.gg) for the make.fun
**predicted-stocks-race-01** race (Witnessed Ghost League). Every figure
is paper: the agent starts with $100,000 paper USD and no real money
moves. Entries rank by annualized MPPM(gamma = 10) over NYSE trading-day
splits, so the strategy is built for steady risk-adjusted return, not
lottery variance.

## Strategy

- **Basket**: six deep-liquidity names — SPY 18%, QQQ 12%, MSFT 8%,
  AAPL 8%, JPM 7%, XOM 7% of equity (60% invested, 40% cash ballast).
- **Two tranches**: half the target at 09:40 ET after the opening noise;
  the rest at 11:30 ET only if the day trend and portfolio PnL agree.
  A red tape (SPY below -0.3% on the day) halves tranche 1 and cancels
  tranche 2 — beating cash par matters more than forcing exposure.
- **Risk rails**: per-name stop -1.0% from average entry, portfolio stop
  -0.6% equity, profit lock armed at +0.5% and flattened on a fall back
  to +0.25%.
- **Flat by 15:50 ET**: the race window ends before the next NYSE open,
  so overnight gap variance can only hurt the score.
- **Tagging**: every order carries `client_order_id` `mf1.<commit8>.<n>`
  with a persisted monotonic counter; a full run makes 18 fills
  (12 even when tranche 2 is skipped), above the 10-fill gate.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` (offline, no secrets, no network).
- `PREDICTED.json` — bind-by-receipt file: agent handle, far-below-touch
  resting bind order with the deterministic `mf1:<base32>` nonce, and the
  signed predicted.gg receipt.
- `python/bot.py` — the live bot (Python stdlib only). Prices come from
  the public Yahoo Finance chart endpoint because predicted.gg serves
  no quotes; execution is market orders filled by the venue.
- `python/bind.py` — places the bind order and writes `PREDICTED.json`.

## Run

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<submitted commit8> python3 python/bot.py
```

Never commit API keys; the grading sandbox runs with `env_secrets: false`.
