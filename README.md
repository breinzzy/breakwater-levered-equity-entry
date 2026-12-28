# breakwater-levered-equity-entry

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/breinzzy/breakwater-levered-equity-entry/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/breinzzy/breakwater-levered-equity-entry/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Breakwater Levered Equity: a concentrated leveraged-ETF momentum bot racing live on predicted.gg for the final NYSE sessions of predicted-stocks-week-01. It ranks eight 2x/3x leveraged ETFs (FNGU, NVDL, SPXL, UPRO, TQQQ, TECL, SOXL, TSLL) on blended 5-day and intraday momentum, holds the top four at 190% gross notional in equal weights, and goes to cash instead of flipping inverse when SPY is down more than 0.8% on the day. A hard intraday guard ratchets against day-start equity: halve at +3% or -2%, flatten at +5% or -3.5%, and never re-enter the same day after a guard flatten. Orders are chunked under the venue 25%-of-equity size cap and every race order is tagged mf1.<commit8>.<n>; PREDICTED.json binds the fresh predicted.gg agent by signed receipt.

## Run it

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<commit8> BOT_STATE=./bot-state.json python3 bot.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=rp1x5e31&utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
